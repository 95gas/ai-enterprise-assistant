import asyncio
import re
import traceback
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from functools import wraps
from json import JSONEncoder
from threading import Event, Lock
from typing import Any, Dict, List, Literal, Optional

import flask_login
import jsonpickle
from flask import (
    Blueprint,
    current_app,
    g,
    jsonify,
    redirect,
    request,
    send_from_directory,
)
from flask_socketio import emit

from config.settings import SettingsManager
from src.domain.schema.user import User
from src.features.authentication.opa import default_opa_enforcer
from src.features.rag.chat.core.service import ChatService
from src.features.rag.chat.core.utils import normalize_chat_name
from src.features.rag.chat.schemas.schemas import AgentProgress
from src.features.rag.chat.shared.hitl import (
    HITLApprovalRequired,
    HITLRejectedError,
    default_hitl_gate,
)
from src.features.rag.chat.tools.google_workspace import (
    WorkspaceNotConfigured,
    disconnect_google_account,
    finish_google_oauth,
    get_google_workspace_status,
    get_user_preferences,
    save_user_preferences,
    start_google_oauth,
)
from src.shared.connectors.postgres.chat import ChatRepo
from src.shared.connectors.postgres.feedback import MessageFeedbackRepo
from src.shared.connectors.postgres.token import TokenRepo
from src.shared.connectors.postgres.user import UserRepo
from src.shared.logging.logger import DebugLogger
from src.shared.models.manager import ModelManager
from src.shared.privacy.nemo_guardrails import GuardrailViolation
from src.shared.privacy.pii_redactor import redact_document_sources
from src.shared.telemetry import GENERAL_CHAT_ORCHESTRATOR, trace_chat_turn

settings = SettingsManager.get_instance().get_settings()

DATE_FORMAT = settings.DATE_FORMAT


class ResponseEncoder(JSONEncoder):
    def default(self, o):
        """Encode an object using the configured default behavior."""
        return o.__dict__


@dataclass
class ChatInteractionRequest:
    """Represents the data for a chat interaction request."""

    invoke: Literal["regenerate", "expand", "chat"]
    selected_language: Literal["en", "it", "zh"]
    user_question: str
    internal_knowledge: bool = True
    # Accepted for compatibility with older clients; backend configuration wins.
    provider: Optional[
        Literal["azure", "openai", "openrouter", "google", "huggingface"]
    ] = None
    llm_model: Optional[str] = None
    checkpoint: Optional[int] = None
    assistant_answer: Optional[Dict] = None
    chat_name: Optional[str] = None
    socket_id: Optional[str] = None
    approval_id: Optional[str] = None
    use_google_workspace: bool = False
    workspace_files: Optional[Dict[str, str]] = None
    uploaded_files: List[Dict[str, str]] = field(default_factory=list)


chat_router = Blueprint("chat_router", __name__)

# --- Safe Globals ---
# These do not depend on `current_app` and can be initialized on import.
response_encoder = ResponseEncoder()
logger = DebugLogger()
_active_chat_cancellations: Dict[tuple[str, str], Event] = {}
_active_chat_completions: Dict[tuple[str, str], Event] = {}
_active_chat_tasks: Dict[
    tuple[str, str], tuple[asyncio.AbstractEventLoop, asyncio.Task]
] = {}
_active_chat_cancellations_lock = Lock()
CHAT_CANCELLATION_WAIT_SECONDS = 10
PLACEHOLDER_CHAT_NAMES = {
    "new chat",
    "conversation title generation request",
}


class ChatExecutionCancelled(Exception):
    pass


def _cancel_active_chat(key: tuple[str, str]) -> tuple[bool, bool]:
    """Cancel active chat."""
    with _active_chat_cancellations_lock:
        cancel_event = _active_chat_cancellations.get(key)
        completion_event = _active_chat_completions.get(key)
        active_task = _active_chat_tasks.get(key)
        if cancel_event is None or completion_event is None:
            return False, False
        cancel_event.set()
        if active_task is not None:
            loop, task = active_task
            if not loop.is_closed():
                loop.call_soon_threadsafe(task.cancel)

    return True, completion_event.wait(CHAT_CANCELLATION_WAIT_SECONDS)


async def _next_response_or_cancel(iterator, cancel_event: Optional[Event]):
    """Return the next response item or stop when cancellation is requested."""
    next_response = asyncio.create_task(iterator.__anext__())
    try:
        while not next_response.done():
            if cancel_event is not None and cancel_event.is_set():
                next_response.cancel()
                try:
                    await next_response
                except asyncio.CancelledError:
                    pass
                raise ChatExecutionCancelled()
            await asyncio.wait({next_response}, timeout=0.1)
        return next_response.result()
    except BaseException:
        if not next_response.done():
            next_response.cancel()
            try:
                await next_response
            except asyncio.CancelledError:
                pass
        raise


# --- Service Loader ---
# This hook runs before *every* request handled by this blueprint.
# It safely initializes all services using `current_app` and stores them
# in `g`, which is a per-request global context.
@chat_router.before_request
def load_services():
    """Load services into the Flask request global `g`."""
    if not hasattr(g, "main_agent"):
        g.main_agent = current_app.main_agent
        g.db_manager = g.main_agent.get_postgres_connection()
        g.user_repo = UserRepo(db_manager=g.db_manager)
        g.chat_manager = ChatRepo(db_manager=g.db_manager)
        g.message_feedback_manager = MessageFeedbackRepo(db_manager=g.db_manager)
        g.token_manager = TokenRepo(db_manager=g.db_manager)


# --- Decorator ---
def setup_route(func):
    """
    A decorator to handle common setup tasks for routes,
    including user identification, logging configuration, and API request logging.
    It now pulls services from the request global `g`.
    """

    @wraps(func)
    @flask_login.login_required
    def decorated_function(*args, **kwargs):
        # `g` is populated by the `before_request` hook before this runs
        """Run the wrapped endpoint after preparing its request context."""
        user_email = flask_login.current_user.email
        g.chat_manager.logger.set_user(user_email)
        g.user_repo.logger.set_user(user_email)
        g.message_feedback_manager.logger.set_user(user_email)
        g.token_manager.logger.set_user(user_email)
        logger.set_user(user_email)  # This is the safe global logger
        logger.set_class_name("conversation")
        logger.set_main_feature("CHAT")
        g.db_manager.config_log(user_email)
        logger.api(f"{request.method} {request.path}")
        # Pass the user object to the route function
        return func(flask_login.current_user, *args, **kwargs)

    return decorated_function


@chat_router.route("/general/v0/settings/preferences", methods=["GET"])
@setup_route
def get_user_preferences_route(current_user):
    """Return preferences belonging to the signed-in user."""
    return jsonify(get_user_preferences(g.db_manager, current_user.email))


@chat_router.route("/general/v0/settings/preferences", methods=["PUT"])
@setup_route
def put_user_preferences_route(current_user):
    """Update language and Google Workspace preference for this user."""
    payload = request.get_json(silent=True) or {}
    try:
        preferences = save_user_preferences(
            g.db_manager, current_user.email, payload
        )
        return jsonify(preferences)
    except (ValueError, WorkspaceNotConfigured) as exc:
        return create_error_response(str(exc), 400)


@chat_router.route("/general/v0/settings/google-workspace", methods=["GET"])
@setup_route
def get_google_workspace_status_route(current_user):
    """Return deployment availability and this user's connection status."""
    return jsonify(get_google_workspace_status(g.db_manager, current_user.email))


@chat_router.route(
    "/general/v0/settings/google-workspace/oauth/start", methods=["POST"]
)
@setup_route
def start_google_workspace_oauth_route(current_user):
    """Start PKCE Google OAuth for the signed-in user."""
    payload = request.get_json(silent=True) or {}
    try:
        authorization_url = start_google_oauth(
            g.db_manager,
            current_user.email,
            payload.get("return_to", "/settings"),
        )
        return jsonify({"authorization_url": authorization_url})
    except WorkspaceNotConfigured as exc:
        return create_error_response(str(exc), 503)


@chat_router.route(
    "/general/v0/settings/google-workspace/oauth/callback", methods=["GET"]
)
def google_workspace_oauth_callback_route():
    """Consume the OAuth state and redirect back to the initiating UI page."""
    try:
        return_to = asyncio.run(
            finish_google_oauth(
                g.db_manager,
                request.args.get("code", ""),
                request.args.get("state", ""),
                request.args.get("error"),
            )
        )
    except WorkspaceNotConfigured as exc:
        from urllib.parse import urlencode

        return redirect(
            "/settings?"
            + urlencode({"google_workspace_error": str(exc)})
        )
    return redirect(return_to)


@chat_router.route("/general/v0/settings/google-workspace", methods=["DELETE"])
@setup_route
def disconnect_google_workspace_route(current_user):
    """Revoke and remove this user's Google authorization grant."""
    try:
        asyncio.run(disconnect_google_account(g.db_manager, current_user.email))
        return jsonify({"connected": False})
    except WorkspaceNotConfigured as exc:
        return create_error_response(str(exc), 400)


def create_error_response(message, status_code=500, log_exception=False):
    """Creates a consistent JSON error response and logs the error."""
    logger.error(f"Error: {message}")
    if log_exception:
        logger.debug(traceback.format_exc())
    return jsonify({"error": {"message": message}}), status_code


def _parse_chat_interaction_request(
    request_data: Dict[str, Any],
) -> ChatInteractionRequest:
    """Parse chat input while ignoring fields retained only by older clients."""
    data = dict(request_data or {})
    if "use_google_workspace" in data and not isinstance(
        data["use_google_workspace"], bool
    ):
        raise ValueError("use_google_workspace must be a boolean.")
    for field_name in ("doc_search", "web_search", "workflow"):
        data.pop(field_name, None)
    return ChatInteractionRequest(**data)


def _chat_title_source(request_data: Dict[str, Any], messages: Any) -> str:
    """Prefer the current user message, then the latest user message in history."""
    question = request_data.get("user_question")
    if isinstance(question, str) and question.strip():
        return question

    if isinstance(messages, list):
        for message in reversed(messages):
            if not isinstance(message, dict) or message.get("role") != "user":
                continue
            content = message.get("content")
            if isinstance(content, str) and content.strip():
                return content
    return ""


def _ensure_chat_title(
    current_user: User, chat_id: str, request_data: Dict[str, Any]
) -> None:
    """Persist a fallback title before execution can fail before title generation."""
    chat = g.chat_manager.get(str(current_user.email), chat_id)
    existing_name = chat.get("name")
    if (
        isinstance(existing_name, str)
        and existing_name.strip()
        and existing_name.strip().casefold() not in PLACEHOLDER_CHAT_NAMES
    ):
        return

    requested_name = request_data.get("chat_name")
    if (
        isinstance(requested_name, str)
        and requested_name.strip()
        and requested_name.strip().casefold() not in PLACEHOLDER_CHAT_NAMES
    ):
        chat_name = requested_name.strip()
    else:
        title_source = _chat_title_source(request_data, chat.get("messages"))
        chat_name = normalize_chat_name(None, title_source)

    g.chat_manager.save(
        str(current_user.email),
        chat_id,
        {
            "chat_name": chat_name,
            "last_edit": datetime.now(timezone.utc).strftime(DATE_FORMAT),
        },
    )


async def handle_streaming_response(
    response_generator,
    chat_id,
    socket_id,
    redactor,
    guardrails,
    user_input: str,
    cancel_event: Optional[Event] = None,
    check_final_output: bool = True,
):
    """Guard the completed response before emitting any generated text."""
    action_frames = []
    streamed_prefix = ""
    last_checked_length = 0
    iterator = response_generator.__aiter__()
    while True:
        try:
            response = await _next_response_or_cancel(iterator, cancel_event)
        except StopAsyncIteration:
            break
        if cancel_event is not None and cancel_event.is_set():
            raise ChatExecutionCancelled()
        if isinstance(response, str):
            if response == streamed_prefix:
                continue
            # Checking every token serializes an extra guardrail model call per
            # chunk. Check on sentence/character cadence instead and always check
            # the complete answer at the end.
            sentence_boundary = response.rstrip().endswith((".", "!", "?", "\n"))
            if len(response) - last_checked_length < 200 and not sentence_boundary:
                continue
            try:
                moderated_prefix = await guardrails.check_output(user_input, response)
            except GuardrailViolation:
                continue
            if cancel_event is not None and cancel_event.is_set():
                raise ChatExecutionCancelled()
            streamed_prefix = response
            last_checked_length = len(response)
            if socket_id:
                emit(
                    f"chat-{chat_id}",
                    moderated_prefix,
                    namespace="/",
                    to=socket_id,
                )
            continue
        else:
            final_resp, status_code = response
            if isinstance(final_resp, AgentProgress):
                frame = {
                    "type": "agent-action",
                    "phase": final_resp.phase,
                    "id": final_resp.id,
                    "tool_name": final_resp.tool_name,
                    "label": final_resp.label,
                    "message": final_resp.message,
                    "detail": final_resp.detail,
                    "language": final_resp.language,
                    "ts": datetime.now(timezone.utc).isoformat(),
                    "tokens_in": None,
                    "tokens_out": None,
                    "duration_ms": final_resp.duration_ms,
                    "meta": {},
                }
                action_frames.append(
                    {key: value for key, value in frame.items() if key != "type"}
                )
                if socket_id:
                    emit(f"chat-{chat_id}", frame, namespace="/", to=socket_id)
                continue
            if hasattr(final_resp, "model_dump"):
                final_resp = final_resp.model_dump()
            final_resp = redact_document_sources(final_resp, redactor)
            if check_final_output and isinstance(final_resp, dict) and isinstance(
                final_resp.get("answer"), str
            ):
                answer = await guardrails.check_output(
                    user_input,
                    final_resp["answer"],
                )
                if cancel_event is not None and cancel_event.is_set():
                    raise ChatExecutionCancelled()
                if not answer.strip():
                    logger.warning(
                        f"Final output guardrails returned an empty answer for chat "
                        f"{chat_id}; using the generic fallback."
                    )
                    answer = (
                        "I couldn't generate a complete answer this time. "
                        "Please try again."
                    )
                final_resp["answer"] = answer
            if isinstance(final_resp, dict) and action_frames:
                metadata = final_resp.get("metadata")
                if not isinstance(metadata, dict):
                    metadata = {}
                metadata["actions"] = action_frames
                final_resp["metadata"] = metadata
            telemetry = current_app.extensions.get("telemetry")
            metadata = (
                final_resp.get("metadata") if isinstance(final_resp, dict) else None
            )
            if telemetry and isinstance(metadata, dict):
                telemetry.record_tokens(
                    input_tokens=int(metadata.get("input_tokens", 0)),
                    output_tokens=int(metadata.get("output_tokens", 0)),
                    workflow=GENERAL_CHAT_ORCHESTRATOR,
                )
            answer = final_resp.get("answer") if isinstance(final_resp, dict) else None
            if socket_id and isinstance(answer, str):
                if not check_final_output and answer != streamed_prefix:
                    answer = await guardrails.check_output(user_input, answer)
                emit(f"chat-{chat_id}", answer, namespace="/", to=socket_id)
            logger.success(f"Request for chat {chat_id} completed successfully.")
            return response_encoder.encode(final_resp), status_code
    return create_error_response("Stream ended without a final response.", 500)


# --- Routes ---
# All routes now use `g.service_name` instead of the old global variables.


@chat_router.route("/general/v0/user_token", methods=["GET"])
@setup_route
def get_user_tokens(current_user):
    """Endpoint to get the token for the current user."""
    try:
        logger.info(f"Getting info tokens for user {current_user.id}.")
        model_status = g.token_manager.get_chat_model_status(current_user.email)
        logger.success("Total tokens retrieved successfully.")
        return model_status
    except Exception as e:
        return create_error_response(f"Failed to get info tokens: {e}")


@chat_router.route("/general/v0/chats", methods=["GET"])
@setup_route
def get_user_chats(current_user):
    """Endpoint to retrieve all chats for the current user."""
    try:
        logger.info(f"Retrieving chats for user {current_user.email}.")
        resp = g.chat_manager.get_all(user_email=current_user.email)
        conversations = resp
        chats = [
            {"name": conv["_source"]["chat_name"], "id": conv["_id"]}
            for conv in conversations
        ]
        logger.success("User chats retrieved successfully.")
        return jsonify(chats)
    except Exception as e:
        return create_error_response(f"Failed to retrieve user chats: {e}")


@chat_router.route("/general/v0/chats", methods=["POST"])
@setup_route
def new_chat(current_user):
    """Endpoint to create a new chat."""
    try:
        request_info = request.get_json()
        if not request_info:
            return create_error_response("Invalid JSON payload.", 400)

        payload = {
            "user": current_user.email,
            "chat_name": request_info.get("chat_name", None),
            "conversation": [],
            "last_edit": datetime.now(timezone.utc).strftime(DATE_FORMAT),
            "creation_date": datetime.now(timezone.utc).strftime(DATE_FORMAT),
        }

        resp = g.chat_manager.add(payload)
        if resp.get("result") == "created":
            response = {"id": resp["_id"], "name": request_info.get("chat_name")}
            logger.success(f"New chat {resp['_id']} created successfully.")
            return response_encoder.encode(response)

        return create_error_response("Failed to create new chat.")
    except Exception as e:
        return create_error_response(f"An error occurred while creating new chat: {e}")


@chat_router.route("/general/v0/chats/<chat_id>", methods=["GET"])
@setup_route
def retrieve_conversation(user, chat_id):
    """Endpoint to retrieve a conversation by its ID."""
    try:
        logger.info(f"Retrieving conversation {chat_id}.")
        conversation = g.chat_manager.get(user_email=str(user.email), chat_id=chat_id)
        return conversation
    except Exception as e:
        return create_error_response(f"Failed to retrieve conversation: {e}")


@chat_router.route("/general/v0/chats/<chat_id>/files/<filename>", methods=["GET"])
@setup_route
def download_chat_file(current_user, chat_id, filename):
    """Download a generated file only when the requester owns its chat."""
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,119}\.(?:md|tex)", filename):
        return create_error_response("File not found.", 404)
    try:
        conversation = g.chat_manager.get(
            user_email=str(current_user.email),
            chat_id=chat_id,
        )
    except ValueError:
        return create_error_response("Chat not found.", 404)
    if not conversation:
        return create_error_response("Chat not found.", 404)
    extension = filename.rsplit(".", 1)[-1]
    mimetype = "text/markdown" if extension == "md" else "application/x-tex"
    return send_from_directory(
        settings.STORAGE_CHATS / chat_id,
        filename,
        as_attachment=request.args.get("download") == "1",
        mimetype=mimetype,
    )


@chat_router.route("/general/v0/chats/<chat_id>", methods=["PATCH"])
@setup_route
def save_conversation(current_user, chat_id):
    """Endpoint to save/update a conversation."""
    try:
        json_full_chat = request.get_json()
        if not isinstance(json_full_chat, dict):
            return create_error_response(
                "Provide a conversation or chat_name to update.", 400
            )
        has_conversation = "conversation" in json_full_chat
        has_chat_name = (
            "chat_name" in json_full_chat and json_full_chat["chat_name"] is not None
        )
        if not has_conversation and not has_chat_name:
            return create_error_response(
                "Provide a conversation or chat_name to update.", 400
            )
        if has_conversation and not isinstance(json_full_chat["conversation"], list):
            return create_error_response("'conversation' must be a list.", 400)
        if "chat_name" in json_full_chat and json_full_chat["chat_name"] is not None:
            if (
                not isinstance(json_full_chat["chat_name"], str)
                or not json_full_chat["chat_name"].strip()
            ):
                return create_error_response("Chat name cannot be empty.", 400)

        payload = {"last_edit": datetime.now(timezone.utc).strftime(DATE_FORMAT)}
        if "conversation" in json_full_chat:
            payload["conversation"] = json_full_chat["conversation"]
        if json_full_chat.get("chat_name") is not None:
            payload["chat_name"] = json_full_chat["chat_name"].strip()
            logger.info("New chat_name has been submitted.")

        resp = g.chat_manager.save(str(current_user.email), chat_id, payload)
        logger.success(f"Conversation {chat_id} saved successfully.")
        return jsonpickle.encode(resp)
    except ValueError:
        return create_error_response("Chat not found.", 404)
    except Exception as e:
        return create_error_response(f"Failed to save conversation: {e}")


@chat_router.route("/general/v0/chats/<chat_id>", methods=["DELETE"])
@setup_route
def delete_chat(current_user, chat_id):
    """Endpoint to delete a chat by its ID."""
    try:
        logger.info(f"Attempting to delete chat {chat_id}.")
        resp = g.chat_manager.delete(current_user.email, chat_id)
        if resp.get("deleted") != 1:
            return create_error_response("Chat not found.", 404)
        logger.success(f"Chat {chat_id} deleted successfully.")
        return jsonify(resp), 200
    except Exception as e:
        return create_error_response(f"Failed to delete chat {chat_id}: {e}")


@chat_router.route(
    "/general/v0/chats/<chat_id>/message-feedback", methods=["POST"]
)
@setup_route
def manage_message_feedback(current_user, chat_id):
    """Submit anonymous feedback for an assistant message in an owned chat."""
    try:
        messages = g.chat_manager.get(current_user.email, chat_id)["messages"]
        payload = request.get_json(silent=True) or {}
        if not isinstance(payload, dict):
            return create_error_response("Feedback data must be an object.", 400)
        message_index = payload.get("message_index")
        rating = payload.get("rating")
        if (
            isinstance(message_index, bool)
            or not isinstance(message_index, int)
            or not isinstance(rating, int)
            or isinstance(rating, bool)
            or rating not in (-1, 1)
        ):
            return create_error_response(
                "A valid message index and rating (-1 or 1) are required.", 400
            )
        if (
            message_index <= 0
            or message_index >= len(messages)
            or messages[message_index].get("role") != "assistant"
            or messages[message_index - 1].get("role") != "user"
        ):
            return create_error_response(
                "Feedback must reference an assistant message and its preceding user message.",
                400,
            )

        result = g.message_feedback_manager.save_message_feedback(
            user_message=messages[message_index - 1].get("content", ""),
            assistant_message=messages[message_index].get("content", ""),
            rating=rating,
        )
        return jsonify(result), 200
    except ValueError:
        return create_error_response("Chat not found.", 404)
    except Exception as e:
        return create_error_response(f"Failed to manage message feedback: {e}")


def _validate_user_access(current_user: User) -> None:
    """
    Checks user's trial status and token limits, raising an exception on failure.
    Uses services from the request global `g`.
    """
    user_info = g.user_repo.get(current_user.id)
    # Check trial expiration
    expiration_date = datetime.strptime(
        user_info.expiring_date_trial, DATE_FORMAT
    ).date()
    if expiration_date < date.today():
        raise PermissionError("Your trial period has expired!")

    if settings.credentials.token_limit_enabled:
        model_status = g.token_manager.get_chat_model_status(current_user.email)
        if model_status["total_tokens_timeframe"] >= user_info.tot_token_limit:
            raise PermissionError("Overall tokens limit reached! Come back tomorrow :)")
        chat_model = model_status["chat_model"]
        if chat_model["tot_tokens_timeframe"] >= chat_model["tokens_limit"]:
            raise PermissionError(
                f"Tokens limit reached for model {chat_model['model']}!"
            )


@chat_router.route("/general/v0/chats/<chat_id>/invoke", methods=["POST"])
@setup_route
def get_answer(current_user, chat_id):
    """Endpoint to invoke the conversation chain."""
    key = (str(current_user.email), chat_id)
    cancel_event = Event()
    completion_event = Event()
    with _active_chat_cancellations_lock:
        if key in _active_chat_cancellations:
            return create_error_response(
                "A response is already running for this chat.", 409
            )
        _active_chat_cancellations[key] = cancel_event
        _active_chat_completions[key] = completion_event

    try:

        async def run_chat_interaction():
            """Run chat interaction."""
            task = asyncio.current_task()
            if task is None:
                raise RuntimeError("Chat execution has no active asyncio task.")
            with _active_chat_cancellations_lock:
                _active_chat_tasks[key] = (asyncio.get_running_loop(), task)
            return await _handle_chat_interaction(
                chat_id,
                current_user,
                request.get_json(),
                cancel_event,
            )

        result = asyncio.run(run_chat_interaction())
        return result
    except asyncio.CancelledError:
        return jsonify({"cancelled": True}), 200
    except ChatExecutionCancelled:
        return jsonify({"cancelled": True}), 200
    except Exception as e:
        if "ResponsibleAIPolicyViolation" in str(e):
            logger.warning("Harmful content detected!")
            return create_error_response(
                "Harmful content detected in your prompt. Please modify it and retry.",
                403,
            )
        return create_error_response(f"Failed to get answer: {e}")
    finally:
        with _active_chat_cancellations_lock:
            if _active_chat_cancellations.get(key) is cancel_event:
                del _active_chat_cancellations[key]
                _active_chat_completions.pop(key, None)
                _active_chat_tasks.pop(key, None)
            completion_event.set()


@chat_router.route("/general/v0/chats/<chat_id>/cancel", methods=["POST"])
@setup_route
def cancel_chat_answer(current_user, chat_id):
    """Cancel chat answer."""
    key = (str(current_user.email), chat_id)
    found, stopped = _cancel_active_chat(key)
    if not found:
        return response_encoder.encode({"cancelled": False})
    if not stopped:
        return create_error_response("Chat response did not stop in time.", 504)
    return response_encoder.encode({"cancelled": True})


@chat_router.route(
    "/general/v0/chats/<chat_id>/approvals/<approval_id>",
    methods=["POST"],
)
@setup_route
def resolve_chat_approval(current_user, chat_id, approval_id):
    """Resolve chat approval."""
    payload = request.get_json(silent=True) or {}
    confirmed = payload.get("confirmed")
    if not isinstance(confirmed, bool):
        return create_error_response("'confirmed' must be a boolean.", 400)

    approval = default_hitl_gate.get_request(approval_id)
    if (
        approval is None
        or approval.user != current_user.email
        or approval.chat_id != chat_id
    ):
        return create_error_response("Approval request not found.", 404)
    if approval.status != "pending":
        return create_error_response("Approval request has already been resolved.", 409)

    if confirmed:
        default_hitl_gate.approve(approval_id, decided_by=current_user.email)
    else:
        default_hitl_gate.reject(
            approval_id,
            decided_by=current_user.email,
            reason=payload.get("justification"),
        )
    return response_encoder.encode({"resolved": True})


@DebugLogger.profile_static(logger=logger)
@trace_chat_turn
async def _handle_chat_interaction(
    chat_id: str,
    current_user: User,
    request_data: Dict[str, Any],
    cancel_event: Optional[Event] = None,
):
    """
    Main handler for chat interactions. Orchestrates validation, setup, and response generation.
    Uses services from the request global `g`.
    """
    try:
        request_data = dict(request_data or {})
        req = _parse_chat_interaction_request(request_data)
        _ensure_chat_title(current_user, chat_id, request_data)

        if not req.user_question:
            return create_error_response("'user_question' is required.", 400)
        redactor = current_app.extensions["pii_redactor"]
        guardrails = current_app.extensions["nemo_guardrails"]

        # Get main_agent from the request global `g`
        main_agent = g.main_agent
        main_agent.user = current_user.email

        # Initialization and Validation
        model_manager = ModelManager()
        model_manager.config_log(current_user.email)
        model_config = settings.llm_synthesis
        provider = model_config.provider
        if not provider and ":" in model_config.model_name:
            provider = model_config.model_name.split(":", 1)[0]
        _validate_user_access(current_user=current_user)

        doc_search_allowed = (
            await default_opa_enforcer.check_permission(current_user, "tool:doc_search")
        ).allowed
        web_search_allowed = (
            await default_opa_enforcer.check_permission(current_user, "tool:web_search")
        ).allowed

        # Get Language Model
        llm = model_manager.get_model_from_config(model_config)
        vision_llm = model_manager.get_agent_vision_model()

        # Prepare Chat Context
        logger.info(f"Received {req.invoke} request for chat '{chat_id}'.")
        chat_service = ChatService(main_agent, redactor, guardrails)
        response_generator = chat_service.invoke(
            chat_id=chat_id,
            user=current_user,
            request=req,
            llm=llm,
            vision_llm=vision_llm,
            provider=provider,
            doc_search_allowed=doc_search_allowed,
            web_search_allowed=web_search_allowed,
            internal_knowledge=req.internal_knowledge,
        )
        return await handle_streaming_response(
            response_generator,
            chat_id,
            req.socket_id,
            redactor,
            guardrails,
            req.user_question,
            cancel_event,
            check_final_output=False,
        )

    except HITLApprovalRequired as e:
        return jsonify(
            {
                "status": "approval_required",
                "approval_id": e.approval_id,
                "tool_name": e.request.tool_name,
                "arguments": e.request.arguments,
                "target_path": e.request.arguments.get("path")
                or e.request.arguments.get("destination"),
                "preview": e.request.arguments.get("content")
                or e.request.arguments.get("edits")
                or e.request.arguments,
                "message": str(e),
            }
        ), 202
    except HITLRejectedError as e:
        return create_error_response(str(e), 403)
    except GuardrailViolation as e:
        logger.warning(f"Guardrail blocked chat {chat_id} at {e.stage}.")
        return create_error_response(
            "The request was blocked by the content safety policy.", 403
        )
    except ChatExecutionCancelled:
        raise
    except (PermissionError, ValueError) as e:
        logger.warning(f"Access denied for user {current_user.email}: {e}")
        return create_error_response(str(e), 400)
    except Exception as e:
        logger.error(
            f"An unexpected error occurred for user {current_user.email}: {e}",
            exc_info=True,
        )
        return create_error_response("An internal server error occurred.", 500)
