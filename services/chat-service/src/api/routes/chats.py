import asyncio
import hashlib
import json
import re
import time
import uuid
from collections.abc import AsyncGenerator
from datetime import date, datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from redis.asyncio import Redis

from src.clients.auth import require_user
from src.clients.opa import default_opa_enforcer
from src.features.rag.chat.api.common import DATE_FORMAT, logger, settings
from src.features.rag.chat.api.dependencies import (
    get_chat_agent,
    get_nemo_guardrails,
    get_pii_redactor,
)
from src.features.rag.chat.api.schemas import (
    ChatCreateRequest,
    ChatInvokeRequest,
    ChatSaveRequest,
    MessageFeedbackRequest,
)
from src.features.rag.chat.core.service import ChatService
from src.features.rag.chat.schemas.schemas import AgentProgress
from src.shared.realtime import _redis_url, emit_socket_event
from src.features.rag.chat.shared.hitl import HITLApprovalRequired, HITLRejectedError
from src.shared.connectors.postgres.chat import ChatRepo
from src.shared.connectors.postgres.feedback import MessageFeedbackRepo
from src.shared.connectors.postgres.token import TokenRepo
from src.shared.connectors.postgres.user import UserRepo
from src.shared.models.manager import ModelManager
from src.shared.privacy.nemo_guardrails import GuardrailViolation

router = APIRouter()
_chat_cancel_store = Redis.from_url(_redis_url(), decode_responses=True)


def _chat_cancel_keys(user_email: str, chat_id: str, turn_id: str) -> tuple[str, str]:
    """Build non-identifying Redis keys for an active turn and its cancel flag."""
    owner_chat = hashlib.sha256(f"{user_email}:{chat_id}".encode()).hexdigest()
    return f"chat-active:{owner_chat}", f"chat-cancel:{turn_id}"


class ChatTurnCancelled(Exception):
    """Raised when the caller cancels an active chat turn."""


async def _next_chat_item(iterator, cancel_key: str):
    """Wait for the next generator item while observing cross-replica cancel state."""
    pending = asyncio.create_task(iterator.__anext__())
    try:
        while not pending.done():
            if await _chat_cancel_store.exists(cancel_key):
                pending.cancel()
                try:
                    await pending
                except asyncio.CancelledError:
                    pass
                except Exception:
                    pass
                raise ChatTurnCancelled()
            await asyncio.wait({pending}, timeout=0.1)
        return pending.result()
    except BaseException:
        if not pending.done():
            pending.cancel()
            try:
                await pending
            except asyncio.CancelledError:
                pass
        raise


@router.get("/general/v0/user_token")
async def get_user_tokens(
    user=Depends(require_user), main_agent=Depends(get_chat_agent)
):
    """Return user tokens."""
    try:
        db_manager = main_agent.get_postgres_connection()
        token_manager = TokenRepo(db_manager=db_manager)
        return token_manager.get_chat_model_status(user.email)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to get token info: {e}")


@router.get("/general/v0/chats")
async def list_chats(user=Depends(require_user), main_agent=Depends(get_chat_agent)):
    """Return the current user chat list."""
    try:
        db_manager = main_agent.get_postgres_connection()
        chat_repo = ChatRepo(db_manager=db_manager)
        conversations = chat_repo.get_all(user_email=user.email)
        return [
            {"name": c["_source"]["chat_name"], "id": c["_id"]} for c in conversations
        ]
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/general/v0/chats")
async def create_chat(
    body: ChatCreateRequest,
    user=Depends(require_user),
    main_agent=Depends(get_chat_agent),
):
    """Create chat."""
    try:
        db_manager = main_agent.get_postgres_connection()
        chat_repo = ChatRepo(db_manager=db_manager)
        payload = {
            "user": user.email,
            "chat_name": body.chat_name,
            "conversation": [],
            "last_edit": datetime.now(timezone.utc).strftime(DATE_FORMAT),
            "creation_date": datetime.now(timezone.utc).strftime(DATE_FORMAT),
        }
        resp = chat_repo.add(payload)
        if resp.get("result") == "created":
            return {"id": resp["_id"], "name": body.chat_name}
        raise HTTPException(status_code=500, detail="Failed to create chat.")
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/general/v0/chats/{chat_id}")
async def get_chat(
    chat_id: str, user=Depends(require_user), main_agent=Depends(get_chat_agent)
):
    """Return chat."""
    try:
        db_manager = main_agent.get_postgres_connection()
        chat_repo = ChatRepo(db_manager=db_manager)
        return chat_repo.get(user_email=user.email, chat_id=chat_id)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/general/v0/chats/{chat_id}/files/{filename}")
async def download_chat_file(
    chat_id: str,
    filename: str,
    download: int = 0,
    user=Depends(require_user),
    main_agent=Depends(get_chat_agent),
):
    """Return a generated file only when the requester owns its chat."""
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,119}\.(?:md|tex)", filename):
        raise HTTPException(status_code=404, detail="File not found.")
    try:
        chat_repo = ChatRepo(db_manager=main_agent.get_postgres_connection())
        chat = chat_repo.get(user_email=user.email, chat_id=chat_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="Chat not found.") from exc
    if not chat:
        raise HTTPException(status_code=404, detail="Chat not found.")
    file_path = Path(settings.STORAGE_CHATS) / chat_id / filename
    if not file_path.is_file():
        raise HTTPException(status_code=404, detail="File not found.")
    media_type = "text/markdown" if filename.endswith(".md") else "application/x-tex"
    return FileResponse(
        file_path,
        media_type=media_type,
        filename=filename if download == 1 else None,
    )


@router.patch("/general/v0/chats/{chat_id}")
async def save_chat(
    chat_id: str,
    body: ChatSaveRequest,
    user=Depends(require_user),
    main_agent=Depends(get_chat_agent),
):
    """Save chat."""
    try:
        if body.conversation is None and body.chat_name is None:
            raise HTTPException(
                status_code=400, detail="Provide a conversation or chat_name to update."
            )
        if body.chat_name is not None and not body.chat_name.strip():
            raise HTTPException(status_code=400, detail="Chat name cannot be empty.")

        db_manager = main_agent.get_postgres_connection()
        chat_repo = ChatRepo(db_manager=db_manager)
        payload = {"last_edit": datetime.now(timezone.utc).strftime(DATE_FORMAT)}
        if body.conversation is not None:
            payload["conversation"] = body.conversation
        if body.chat_name is not None:
            payload["chat_name"] = body.chat_name.strip()
        return chat_repo.save(user.email, chat_id, payload)
    except HTTPException:
        raise
    except ValueError as e:
        raise HTTPException(status_code=404, detail="Chat not found.") from e
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/general/v0/chats/{chat_id}")
async def delete_chat(
    chat_id: str, user=Depends(require_user), main_agent=Depends(get_chat_agent)
):
    """Delete chat."""
    try:
        db_manager = main_agent.get_postgres_connection()
        chat_repo = ChatRepo(db_manager=db_manager)
        resp = chat_repo.delete(user.email, chat_id)
        if resp.get("deleted") != 1:
            raise HTTPException(status_code=404, detail="Chat not found.")
        return resp
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/general/v0/chats/{chat_id}/message-feedback")
async def save_message_feedback(
    chat_id: str,
    body: MessageFeedbackRequest,
    user=Depends(require_user),
    main_agent=Depends(get_chat_agent),
):
    """Store anonymous feedback for one assistant message."""
    db_manager = main_agent.get_postgres_connection()
    chat_repo = ChatRepo(db_manager=db_manager)
    message_feedback_repo = MessageFeedbackRepo(db_manager=db_manager)
    try:
        messages = chat_repo.get(user.email, chat_id)["messages"]
    except ValueError:
        raise HTTPException(status_code=404, detail="Chat not found.")

    message_index = body.message_index
    if (
        message_index >= len(messages)
        or messages[message_index].get("role") != "assistant"
        or messages[message_index - 1].get("role") != "user"
    ):
        raise HTTPException(
            status_code=400,
            detail="Feedback must reference an assistant message and its preceding user message.",
        )

    return message_feedback_repo.save_message_feedback(
        user_message=messages[message_index - 1].get("content", ""),
        assistant_message=messages[message_index].get("content", ""),
        rating=body.rating,
    )


async def _build_chat_generator(
    chat_id: str,
    body: ChatInvokeRequest,
    user,
    main_agent,
    pii_redactor,
    nemo_guardrails,
):
    """Authorize the turn and build the shared chat event generator."""
    if not body.user_question:
        raise HTTPException(status_code=400, detail="'user_question' is required.")

    stage_started = time.perf_counter()
    logger.info("chat_invoke stage_start=user_access_validation")
    main_agent.user = user.email
    db_manager = main_agent.get_postgres_connection()
    user_repo = UserRepo(db_manager=db_manager)
    token_manager = TokenRepo(db_manager=db_manager)

    model_config = settings.llm_synthesis
    provider = model_config.provider
    if not provider:
        raise ValueError("The configured chat model must specify a provider.")
    _validate_user_access(user, user_repo, token_manager)
    logger.info(
        f"chat_invoke stage_done=user_access_validation elapsed_ms="
        f"{(time.perf_counter() - stage_started) * 1000:.1f}"
    )

    stage_started = time.perf_counter()
    logger.info("chat_invoke stage_start=opa_document_permission")
    doc_search_allowed = (
        await default_opa_enforcer.check_permission(user, "tool:doc_search")
    ).allowed
    logger.info(
        f"chat_invoke stage_done=opa_document_permission elapsed_ms="
        f"{(time.perf_counter() - stage_started) * 1000:.1f}"
    )

    stage_started = time.perf_counter()
    logger.info("chat_invoke stage_start=opa_web_permission")
    web_search_allowed = (
        await default_opa_enforcer.check_permission(user, "tool:web_search")
    ).allowed
    logger.info(
        f"chat_invoke stage_done=opa_web_permission elapsed_ms="
        f"{(time.perf_counter() - stage_started) * 1000:.1f}"
    )

    stage_started = time.perf_counter()
    logger.info("chat_invoke stage_start=opa_filesystem_permission")
    filesystem_allowed = (
        await default_opa_enforcer.check_permission(user, "tool:filesystem")
    ).allowed
    logger.info(
        f"chat_invoke stage_done=opa_filesystem_permission elapsed_ms="
        f"{(time.perf_counter() - stage_started) * 1000:.1f}"
    )

    stage_started = time.perf_counter()
    logger.info("chat_invoke stage_start=model_client_setup")
    model_manager = ModelManager()
    model_manager.config_log(user.email)
    llm = model_manager.get_model_from_config(model_config)
    vision_llm = model_manager.get_agent_vision_model()
    logger.info(
        f"chat_invoke stage_done=model_client_setup elapsed_ms="
        f"{(time.perf_counter() - stage_started) * 1000:.1f}"
    )

    logger.info("chat_invoke stage_done=generator_setup")
    chat_service = ChatService(main_agent, pii_redactor, nemo_guardrails)
    return chat_service.invoke(
        chat_id=chat_id,
        user=user,
        request=body,
        llm=llm,
        vision_llm=vision_llm,
        provider=provider,
        doc_search_allowed=doc_search_allowed,
        web_search_allowed=web_search_allowed,
        filesystem_allowed=filesystem_allowed,
        internal_knowledge=body.internal_knowledge,
    )


@router.post("/general/v0/chats/{chat_id}/invoke")
async def invoke_chat(
    chat_id: str,
    body: ChatInvokeRequest,
    user=Depends(require_user),
    main_agent=Depends(get_chat_agent),
    pii_redactor=Depends(get_pii_redactor),
    nemo_guardrails=Depends(get_nemo_guardrails),
):
    """Invoke the LLM agent pipeline and return the final response."""
    request_started = time.perf_counter()
    logger.info("chat_invoke stage_start=redis_active_turn_lock")
    turn_id = uuid.uuid4().hex
    active_key, cancel_key = _chat_cancel_keys(user.email, chat_id, turn_id)
    if not await _chat_cancel_store.set(active_key, turn_id, ex=3600, nx=True):
        raise HTTPException(status_code=409, detail="A chat turn is already active.")
    logger.info(
        f"chat_invoke stage_done=redis_active_turn_lock elapsed_ms="
        f"{(time.perf_counter() - request_started) * 1000:.1f}"
    )

    try:
        stage_started = time.perf_counter()
        logger.info("chat_invoke stage_start=generator_setup")
        response_generator = await _build_chat_generator(
            chat_id, body, user, main_agent, pii_redactor, nemo_guardrails
        )
        logger.info(
            f"chat_invoke stage_done=generator_setup elapsed_ms="
            f"{(time.perf_counter() - stage_started) * 1000:.1f}"
        )
        final_response = None
        action_frames = []
        output_guardrail_checks = 0
        iterator = response_generator.__aiter__()
        first_item = True

        while True:
            try:
                if first_item:
                    logger.info("chat_invoke stage_start=first_pipeline_item")
                    first_item_started = time.perf_counter()
                response = await _next_chat_item(iterator, cancel_key)
            except StopAsyncIteration:
                break
            if first_item:
                logger.info(
                    f"chat_invoke stage_done=first_pipeline_item "
                    f"item_type={type(response).__name__} elapsed_ms="
                    f"{(time.perf_counter() - first_item_started) * 1000:.1f}"
                )
                first_item = False
            if isinstance(response, str):
                if output_guardrail_checks == 0:
                    logger.info("chat_invoke stage_start=first_output_guardrail")
                output_guardrail_started = time.perf_counter()
                try:
                    moderated = await nemo_guardrails.check_output(
                        body.user_question, response
                    )
                except GuardrailViolation:
                    if output_guardrail_checks == 0:
                        logger.info(
                            "chat_invoke stage_done=first_output_guardrail "
                            f"blocked=true elapsed_ms="
                            f"{(time.perf_counter() - output_guardrail_started) * 1000:.1f}"
                        )
                    output_guardrail_checks += 1
                    continue
                output_guardrail_elapsed_ms = (
                    time.perf_counter() - output_guardrail_started
                ) * 1000
                if output_guardrail_checks == 0 or output_guardrail_elapsed_ms >= 1000:
                    logger.info(
                        f"chat_invoke stage_done=first_output_guardrail "
                        f"elapsed_ms={output_guardrail_elapsed_ms:.1f}"
                    )
                output_guardrail_checks += 1
                if moderated.strip():
                    emit_socket_event(
                        f"chat-{chat_id}", moderated, body.socket_id
                    )
                continue
            final_resp, _ = response
            if isinstance(final_resp, AgentProgress):
                frame = {
                    "phase": final_resp.phase,
                    "id": final_resp.id,
                    "tool_name": final_resp.tool_name,
                    "label": final_resp.label,
                    "message": final_resp.message,
                    "detail": final_resp.detail,
                    "language": final_resp.language,
                    "ts": datetime.now(timezone.utc).isoformat(),
                    "duration_ms": final_resp.duration_ms,
                }
                action_frames.append(frame)
                emit_socket_event(
                    f"chat-{chat_id}",
                    {"type": "agent-action", **frame},
                    body.socket_id,
                )
                continue

            if hasattr(final_resp, "model_dump"):
                final_resp = final_resp.model_dump()
            if isinstance(final_resp, dict) and action_frames:
                metadata = final_resp.get("metadata") or {}
                metadata["actions"] = action_frames
                final_resp["metadata"] = metadata
            final_response = final_resp
            if isinstance(final_resp, dict) and isinstance(
                final_resp.get("answer"), str
            ):
                emit_socket_event(
                    f"chat-{chat_id}", final_resp["answer"], body.socket_id
                )

        if final_response is None:
            raise HTTPException(
                status_code=500, detail="Stream ended without a final response."
            )

        return final_response

    except ChatTurnCancelled:
        raise HTTPException(status_code=409, detail="Chat turn cancelled.")
    except GuardrailViolation:
        raise HTTPException(status_code=403, detail="Blocked by content safety policy.")
    except HITLApprovalRequired as e:
        return JSONResponse(
            status_code=202,
            content={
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
            },
        )
    except HITLRejectedError as e:
        raise HTTPException(status_code=403, detail=str(e))
    except PermissionError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Chat invocation error: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Internal server error.")
    finally:
        logger.info(
            f"chat_invoke stage_start=redis_cleanup elapsed_ms="
            f"{(time.perf_counter() - request_started) * 1000:.1f}"
        )
        await _chat_cancel_store.eval(
            """
            if redis.call('GET', KEYS[1]) == ARGV[1] then
                redis.call('DEL', KEYS[1])
            end
            redis.call('DEL', KEYS[2])
            return 1
            """,
            2,
            active_key,
            cancel_key,
            turn_id,
        )
        logger.info(
            f"chat_invoke stage_done=redis_cleanup total_elapsed_ms="
            f"{(time.perf_counter() - request_started) * 1000:.1f}"
        )


@router.post("/general/v0/chats/{chat_id}/cancel", status_code=202)
async def cancel_chat_turn(
    chat_id: str,
    user=Depends(require_user),
    main_agent=Depends(get_chat_agent),
):
    """Request cancellation of the caller's active chat turn."""
    chat_repo = ChatRepo(db_manager=main_agent.get_postgres_connection())
    try:
        chat_repo.get(user_email=user.email, chat_id=chat_id)
    except (KeyError, ValueError) as exc:
        raise HTTPException(status_code=404, detail="Chat not found.") from exc

    active_key, _ = _chat_cancel_keys(user.email, chat_id, "")
    turn_id = await _chat_cancel_store.get(active_key)
    if not turn_id:
        raise HTTPException(status_code=409, detail="No active chat turn was found.")
    _, cancel_key = _chat_cancel_keys(user.email, chat_id, turn_id)
    await _chat_cancel_store.set(cancel_key, "1", ex=3600)
    return {"status": "cancellation_requested"}


@router.post("/general/v0/chats/{chat_id}/invoke/stream")
async def invoke_chat_stream(
    chat_id: str,
    body: ChatInvokeRequest,
    user=Depends(require_user),
    main_agent=Depends(get_chat_agent),
    pii_redactor=Depends(get_pii_redactor),
    nemo_guardrails=Depends(get_nemo_guardrails),
):
    """Stream progress frames, answer chunks and the final response as SSE."""

    async def events() -> AsyncGenerator[bytes, None]:
        def frame(event: str, payload: object) -> bytes:
            return (
                f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
            ).encode()

        try:
            generator = await _build_chat_generator(
                chat_id, body, user, main_agent, pii_redactor, nemo_guardrails
            )
            async for item in generator:
                if isinstance(item, str):
                    checked = await nemo_guardrails.check_output(
                        body.user_question, item
                    )
                    if checked.strip():
                        yield frame("answer", {"text": checked})
                    continue
                final_resp, _ = item
                if isinstance(final_resp, AgentProgress):
                    yield frame("progress", final_resp.model_dump())
                    continue
                if hasattr(final_resp, "model_dump"):
                    final_resp = final_resp.model_dump()
                yield frame("result", final_resp)
        except GuardrailViolation:
            yield frame("error", {"message": "Blocked by content safety policy."})
        except HITLApprovalRequired as exc:
            yield frame(
                "approval_required",
                {
                    "approval_id": exc.approval_id,
                    "tool_name": exc.request.tool_name,
                    "arguments": exc.request.arguments,
                    "target_path": exc.request.arguments.get("path")
                    or exc.request.arguments.get("destination"),
                    "preview": exc.request.arguments.get("content")
                    or exc.request.arguments.get("edits")
                    or exc.request.arguments,
                    "message": str(exc),
                },
            )
        except Exception as exc:  # noqa: BLE001 - stream an error frame to the client
            logger.error(f"Streaming chat invocation failed: {exc}", exc_info=True)
            yield frame("error", {"message": str(exc)})

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def _validate_user_access(current_user, user_repo: UserRepo, token_manager: TokenRepo):
    """Check trial status and token limits."""
    user_info = user_repo.get(current_user.id)

    expiration_date = datetime.strptime(
        user_info.expiring_date_trial, DATE_FORMAT
    ).date()
    if expiration_date < date.today():
        raise PermissionError("Your trial period has expired!")

    if settings.credentials.token_limit_enabled:
        model_status = token_manager.get_chat_model_status(current_user.email)
        if model_status["total_tokens_timeframe"] >= user_info.tot_token_limit:
            raise PermissionError("Overall tokens limit reached!")
        chat_model = model_status["chat_model"]
        if chat_model["tot_tokens_timeframe"] >= chat_model["tokens_limit"]:
            raise PermissionError(
                f"Tokens limit reached for model {chat_model['model']}!"
            )
