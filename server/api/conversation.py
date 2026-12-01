from functools import wraps
from json import JSONEncoder
import asyncio, traceback, jsonpickle
import re
from dataclasses import dataclass, field
from datetime import datetime, date, timezone
from threading import Event, Lock
from typing import List, Dict, Any, Optional, Literal

import flask_login
from flask_socketio import emit
from flask import Blueprint, request, jsonify, current_app, g, send_from_directory

from llama_index.core.base.llms.types import ChatMessage

from src.common.connectors.postgres.feedback import FeedbackRepo
from src.common.connectors.postgres.token import TokenRepo
from src.common.connectors.postgres.chat import ChatRepo
from src.common.connectors.postgres.user import UserRepo
from src.common.models.manager import ModelManager, get_default_chat_model_config
from src.services.chat.schema import AgentProgress
from src.common.logging.logger import DebugLogger
from src.common.privacy.pii_redactor import redact_document_sources
from src.common.privacy.nemo_guardrails import GuardrailViolation
from src.services.chat.hitl import HITLApprovalRequired, HITLRejectedError, default_hitl_gate
from src.services.chat.code_sandbox import validate_workspace_files
from src.services.chat.attachments import decode_chat_attachments
from src.services.authentication.opa import default_opa_enforcer
from src.common.telemetry import trace_chat_turn
from src.schema.user import User
from config.settings import SettingsManager

settings = SettingsManager.get_instance().get_settings()

MODELS_INFO_DICT = settings.models_info.model_dump()
DATE_FORMAT = settings.DATE_FORMAT


class ResponseEncoder(JSONEncoder):
    def default(self, o):
        return o.__dict__


@dataclass
class ChatInteractionRequest:
    """Represents the data for a chat interaction request."""
    invoke: Literal["regenerate", "expand", "chat"]
    selected_language: Literal["en", "it", "zh"]
    workflow: Literal[
        "ExampleQuestions",
        "FocusMode",
        "UserSupport",
        "QA",
        "Report",
        "AllForOne",
        "General",
        "DeepResearch",
        "AdminAssistant",
    ]
    user_question: str
    internal_knowledge: bool
    # Accepted for compatibility with older clients; backend configuration wins.
    provider: Optional[Literal["azure", "openai", "openrouter", "google", "ollama", "huggingface"]] = None
    llm_model: Optional[str] = None
    checkpoint: Optional[int] = None
    assistant_answer: Optional[Dict] = None
    chat_name: Optional[str] = None
    socket_id: Optional[str] = None
    approval_id: Optional[str] = None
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


class ChatExecutionCancelled(Exception):
    pass


def _cancel_active_chat(key: tuple[str, str]) -> tuple[bool, bool]:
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
    if not hasattr(g, 'main_agent'):
        g.main_agent = current_app.main_agent
        g.db_manager = g.main_agent.get_postgres_connection()
        g.user_repo = UserRepo(db_manager=g.db_manager)
        g.chat_manager = ChatRepo(db_manager=g.db_manager)
        g.feedback_manager = FeedbackRepo(db_manager=g.db_manager)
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
        user_email = flask_login.current_user.email
        g.chat_manager.logger.set_user(user_email)
        g.user_repo.logger.set_user(user_email)
        g.feedback_manager.logger.set_user(user_email)
        g.token_manager.logger.set_user(user_email)
        logger.set_user(user_email)  # This is the safe global logger
        logger.set_class_name("conversation")
        logger.set_main_feature("CHAT")
        g.db_manager.config_log(user_email)
        logger.api(f"{request.method} {request.path}")
        # Pass the user object to the route function
        return func(flask_login.current_user, *args, **kwargs)

    return decorated_function


def create_error_response(message, status_code=500, log_exception=False):
    """Creates a consistent JSON error response and logs the error."""
    logger.error(f"Error: {message}")
    if log_exception:
        logger.debug(traceback.format_exc())
    return jsonify({"error": {"message": message}}), status_code


async def handle_streaming_response(
    response_generator,
    chat_id,
    socket_id,
    redactor,
    guardrails,
    workflow: str,
    user_input: str,
    cancel_event: Optional[Event] = None,
):
    """Guard the completed response before emitting any generated text."""
    action_frames = []
    streamed_prefix = ""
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
            try:
                moderated_prefix = await guardrails.check_output(user_input, response)
            except GuardrailViolation:
                continue
            if cancel_event is not None and cancel_event.is_set():
                raise ChatExecutionCancelled()
            streamed_prefix = response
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
                    "detail": None,
                    "language": final_resp.language,
                    "ts": datetime.now(timezone.utc).isoformat(),
                    "tokens_in": None,
                    "tokens_out": None,
                    "duration_ms": final_resp.duration_ms,
                    "meta": {},
                }
                action_frames.append({key: value for key, value in frame.items() if key != "type"})
                if socket_id:
                    emit(f"chat-{chat_id}", frame, namespace="/", to=socket_id)
                continue
            if hasattr(final_resp, "model_dump"):
                final_resp = final_resp.model_dump()
            final_resp = redact_document_sources(final_resp, redactor)
            if isinstance(final_resp, dict) and isinstance(final_resp.get("answer"), str):
                answer = await guardrails.check_output(
                    user_input,
                    final_resp["answer"],
                )
                if cancel_event is not None and cancel_event.is_set():
                    raise ChatExecutionCancelled()
                final_resp["answer"] = answer
            if isinstance(final_resp, dict) and action_frames:
                metadata = final_resp.get("metadata")
                if not isinstance(metadata, dict):
                    metadata = {}
                metadata["actions"] = action_frames
                final_resp["metadata"] = metadata
            telemetry = current_app.extensions.get("telemetry")
            metadata = final_resp.get("metadata") if isinstance(final_resp, dict) else None
            if telemetry and isinstance(metadata, dict):
                telemetry.record_tokens(
                    input_tokens=int(metadata.get("input_tokens", 0)),
                    output_tokens=int(metadata.get("output_tokens", 0)),
                    workflow=workflow,
                )
            answer = final_resp.get("answer") if isinstance(final_resp, dict) else None
            if socket_id and isinstance(answer, str):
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
        limit_info_models = g.token_manager.get_limits_info_per_model(user_email=current_user.email,
                                                                         models_info_dict=MODELS_INFO_DICT)

        tokens_usage_dict = g.token_manager.get_overall_tokens_usage_per_model(user_email=current_user.email,
                                                                                  limit_info_models=limit_info_models)
        grouped_tokens_info = list()
        for model_info in MODELS_INFO_DICT["chat_models"]:
            custom_name = model_info["custom_name"]
            provider = model_info["provider"]
            actual_model_name = MODELS_INFO_DICT["providers"][provider][custom_name]["actual_model_name"]
            g.token_manager.check_and_update_resetting_datetime(
                model_name=actual_model_name,
                limit_info_models=limit_info_models
            )
            limit_info_models[actual_model_name][provider].update(
                tokens_usage_dict.get(actual_model_name).get(provider))
            limit_info_models[actual_model_name][provider].update(MODELS_INFO_DICT["providers"][provider][custom_name])
            grouped_tokens_info.append({custom_name: {provider: limit_info_models[actual_model_name][provider]}})

        logger.success("Total tokens retrieved successfully.")
        return grouped_tokens_info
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
        chats = [{"name": conv["_source"]["chat_name"], "id": conv["_id"]} for conv in conversations]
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

        payload = {"user": current_user.email,
                   "chat_name": request_info.get("chat_name", None),
                   "conversation": [],
                   "last_edit": datetime.now(timezone.utc).strftime(DATE_FORMAT),
                   "creation_date": datetime.now(timezone.utc).strftime(DATE_FORMAT)}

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
            return create_error_response("Provide a conversation or chat_name to update.", 400)
        has_conversation = "conversation" in json_full_chat
        has_chat_name = "chat_name" in json_full_chat and json_full_chat["chat_name"] is not None
        if not has_conversation and not has_chat_name:
            return create_error_response("Provide a conversation or chat_name to update.", 400)
        if has_conversation and not isinstance(json_full_chat["conversation"], list):
            return create_error_response("'conversation' must be a list.", 400)
        if "chat_name" in json_full_chat and json_full_chat["chat_name"] is not None:
            if not isinstance(json_full_chat["chat_name"], str) or not json_full_chat["chat_name"].strip():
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


@chat_router.route("/general/v0/chats/<chat_id>/feedback", methods=["POST"])
@setup_route
def run_ingest_feedback(current_user, chat_id):
    """Endpoint to ingest user feedback."""
    try:
        feedback = request.get_json().get("feedback")
        if not feedback:
            return create_error_response("Feedback data is required.", 400)
        feedback["user_email"] = current_user.email
        feedback["timestamp"] = datetime.now(timezone.utc).strftime(DATE_FORMAT)
        logger.info(f"Saving feedback for chat {chat_id}.")
        response = g.feedback_manager.save(chat_id, feedback)
        logger.success("Feedback saved successfully.")
        return response
    except Exception as e:
        return create_error_response(f"Failed to save feedback: {e}")


def _validate_user_access(current_user: User, selected_model_name: str, selected_provider: str) -> None:
    """
    Checks user's trial status and token limits, raising an exception on failure.
    Uses services from the request global `g`.
    """
    user_info = g.user_repo.get(current_user.id)
    actual_model_name = MODELS_INFO_DICT["providers"][selected_provider][selected_model_name]["actual_model_name"]
    # Check trial expiration
    expiration_date = datetime.strptime(user_info.expiring_date_trial, DATE_FORMAT).date()
    if expiration_date < date.today():
        raise PermissionError("Your trial period has expired!")

    # Check and update token reset datetime
    limit_info_models = g.token_manager.get_limits_info_per_model(user_email=current_user.email,
                                                                     models_info_dict=MODELS_INFO_DICT)

    g.token_manager.check_and_update_resetting_datetime(model_name=actual_model_name,
                                                           limit_info_models=limit_info_models)

    # Check token limits
    token_info = g.token_manager.get_overall_tokens_usage_per_model(user_email=current_user.email,
                                                                       limit_info_models=limit_info_models)
    total_usage = sum(data.get("tot_tokens_timeframe", 0)
                      for model_data in token_info.values()
                      for data in model_data.values())
    if total_usage >= user_info.tot_token_limit:
        raise PermissionError("Overall tokens limit reached! Come back tomorrow :)")

    tot_tokens_timeframe = token_info.get(actual_model_name, {}).get(selected_provider, {}).get("tot_tokens_timeframe",
                                                                                                0)
    tokens_limit = limit_info_models.get(actual_model_name, {}).get(selected_provider, {}).get("tokens_limit", 0)
    if tot_tokens_timeframe >= tokens_limit:  # If triggered, you can edit limit in ES
        raise PermissionError(f"Tokens limit reached for model {selected_model_name}!")


def _prepare_chat_history(chat_manager,
                          conversation,
                          user_message: ChatMessage,
                          interaction_type: str,
                          checkpoint: int) -> List:
    """Initializes and returns the correct chat history based on the interaction type."""
    messages = conversation.get("messages", [])
    messages = messages[:checkpoint]
    chat_manager.initialize_chat(chat_history=messages)
    chat_history = chat_manager.get_chat_history()
    chat_history.append(user_message)
    chat_manager.chat_history_manager.set_history(chat_history)
    return chat_history


@chat_router.route("/general/v0/chats/<chat_id>/invoke", methods=["POST"])
@setup_route
def get_answer(current_user, chat_id):
    """Endpoint to invoke the conversation chain."""
    key = (str(current_user.email), chat_id)
    cancel_event = Event()
    completion_event = Event()
    with _active_chat_cancellations_lock:
        if key in _active_chat_cancellations:
            return create_error_response("A response is already running for this chat.", 409)
        _active_chat_cancellations[key] = cancel_event
        _active_chat_completions[key] = completion_event

    try:
        async def run_chat_interaction():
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

        result = asyncio.run(
            run_chat_interaction()
        )
        return result
    except asyncio.CancelledError:
        return jsonify({"cancelled": True}), 200
    except ChatExecutionCancelled:
        return jsonify({"cancelled": True}), 200
    except Exception as e:
        if "ResponsibleAIPolicyViolation" in str(e):
            logger.warning("Harmful content detected!")
            return create_error_response("Harmful content detected in your prompt. Please modify it and retry.", 403)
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
async def _handle_chat_interaction(chat_id: str,
                                   current_user: User,
                                   request_data: Dict[str, Any],
                                   cancel_event: Optional[Event] = None):
    """
    Main handler for chat interactions. Orchestrates validation, setup, and response generation.
    Uses services from the request global `g`.
    """
    try:
        request_data = dict(request_data or {})
        request_data.pop("doc_search", None)
        request_data.pop("web_search", None)
        req = ChatInteractionRequest(**request_data)

        if not req.user_question:
            return create_error_response("'user_question' is required.", 400)
        validate_workspace_files(req.workspace_files)
        decode_chat_attachments(req.uploaded_files)
        if req.workflow not in {
            "ExampleQuestions", "FocusMode", "UserSupport", "QA", "Report",
            "AllForOne", "General", "DeepResearch",
        }:
            return create_error_response("Unsupported chat workflow.", 400)

        redactor = current_app.extensions["pii_redactor"]
        guardrails = current_app.extensions["nemo_guardrails"]
        req.user_question = await guardrails.check_input(req.user_question)

        # Get main_agent from the request global `g`
        main_agent = g.main_agent
        main_agent.user = current_user.email

        # Initialization and Validation
        model_manager = ModelManager()
        model_manager.config_log(current_user.email)
        model_config = get_default_chat_model_config()
        provider = model_config["provider"]
        custom_name = model_config["custom_name"]

        _validate_user_access(current_user=current_user,
                              selected_model_name=custom_name,
                              selected_provider=provider)

        doc_search_allowed = (
            await default_opa_enforcer.check_permission(current_user, "tool:doc_search")
        ).allowed
        web_search_allowed = (
            await default_opa_enforcer.check_permission(current_user, "tool:web_search")
        ).allowed

        # Get Language Model
        llm = model_manager.get_model(model_config)
        vision_llm = model_manager.get_agent_vision_model()

        # Prepare Chat Context
        chat_manager = main_agent.get_new_chat_manager()
        user_message = chat_manager.chat_history_manager._create_user_message(
            user_query=req.user_question
        )
        conversation = g.chat_manager.get(user_email=str(current_user.email), chat_id=chat_id)
        conversation = redact_document_sources(conversation, redactor)

        chat_history = _prepare_chat_history(chat_manager=chat_manager,
                                             user_message=user_message,
                                             interaction_type=req.invoke,
                                             checkpoint=req.checkpoint,
                                             conversation=conversation)

        logger.info(f"Received {req.invoke} request for chat '{chat_id}'.")

        workflow = req.workflow

        req_info = {
            "chat_id": chat_id,
            "workflow": workflow,  # req.workflow,
            "chat_history": chat_history,
            "provider": provider,
            "user_roles": current_user.groups,
            "doc_search": doc_search_allowed,
            "web_search": web_search_allowed,
            "internal_knowledge": req.internal_knowledge,
            "selected_language": req.selected_language,
            "prev_answer": ChatMessage(role="assistant",
                                       content=req.assistant_answer["content"],
                                       additional_kwargs={"sources": req.assistant_answer["sources"]}) if req.assistant_answer else None,
            "generate_chat_name": not req.chat_name or req.chat_name.strip().casefold() == "conversation title generation request",
            "provided_sources": [],  # provided_sources,
            "approval_id": req.approval_id,
            "workspace_files": req.workspace_files or {},
            "uploaded_files": req.uploaded_files,
            "vision_llm": vision_llm,
        }

        # Generate Answer
        response_generator = chat_manager.get_answer(llm=llm,
                                                     req_info=req_info)
        return await handle_streaming_response(
            response_generator,
            chat_id,
            req.socket_id,
            redactor,
            guardrails,
            req.workflow,
            req.user_question,
            cancel_event,
        )

    except HITLApprovalRequired as e:
        return jsonify({
            "status": "approval_required",
            "approval_id": e.approval_id,
            "tool_name": e.request.tool_name,
            "arguments": e.request.arguments,
            "message": str(e),
        }), 202
    except HITLRejectedError as e:
        return create_error_response(str(e), 403)
    except GuardrailViolation as e:
        logger.warning(f"Guardrail blocked chat {chat_id} at {e.stage}.")
        return create_error_response("The request was blocked by the content safety policy.", 403)
    except ChatExecutionCancelled:
        raise
    except (PermissionError, ValueError) as e:
        logger.warning(f"Access denied for user {current_user.email}: {e}")
        return create_error_response(str(e), 400)
    except Exception as e:
        logger.error(f"An unexpected error occurred for user {current_user.email}: {e}", exc_info=True)
        return create_error_response("An internal server error occurred.", 500)