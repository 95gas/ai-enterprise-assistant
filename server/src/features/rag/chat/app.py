"""
Chat Microservice — Standalone FastAPI application.

Handles:
  • Authentication (login / logout / session check)
  • Chat CRUD (create, list, retrieve, update, delete)
  • Chat invocation (streaming answers through the agent pipeline)
  • User token limits
  • Feedback ingestion
  • WebSocket (SocketIO) support for real-time streaming

This service is a thin HTTP layer on top of the existing core modules:
  src.features.rag.chat                      – ChatManager, QAManager, agents, workflows
  src.features.rag.knowledge_retrieval       – VectorKnowledgeRetrieval, CustomRetriever
  src.features.authentication     – AuthService, JWT
"""

import os
from contextlib import asynccontextmanager
from datetime import datetime, date, timezone
from typing import Any, Dict, List, Optional, Literal

import httpx
from fastapi import FastAPI, HTTPException, Depends
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

# ---------------------------------------------------------------------------
# Project imports
# ---------------------------------------------------------------------------
from src.shared.logging.logger import DebugLogger
from src.shared.privacy.pii_redactor import (
    get_default_redactor,
    redact_document_sources,
)
from src.shared.privacy.nemo_guardrails import NemoGuardrailsService, GuardrailViolation
from src.shared.telemetry import configure_fastapi_metrics
from src.shared.models.manager import ModelManager
from src.shared.connectors.postgres.chat import ChatRepo
from src.shared.connectors.postgres.feedback import MessageFeedbackRepo
from src.shared.connectors.postgres.token import TokenRepo
from src.shared.connectors.postgres.user import UserRepo
from features.rag.knowledge_retrieval.orchestrator import get_main_agent
from features.rag.chat.components.hitl import (
    HITLApprovalRequired,
    HITLRejectedError,
    default_hitl_gate,
)
from features.rag.chat.components.code_sandbox import validate_workspace_files
from features.rag.chat.components.attachments import decode_chat_attachments
from features.rag.chat.schemas.schemas import AgentProgress
from src.features.authentication.client import require_user
from src.features.authentication.opa import default_opa_enforcer
from src.shared.models.messages import ChatMessage
from config.settings import SettingsManager

settings = SettingsManager.get_instance().get_settings()

# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------
ORIGINS = settings.system.allowed_origins
PORT = int(os.getenv("CHAT_SERVICE_PORT", "8001"))
DATE_FORMAT = settings.DATE_FORMAT

logger = DebugLogger(user="system", class_name="chat-service", main_feature="SYSTEM")

# ---------------------------------------------------------------------------
# Shared singletons (populated during lifespan)
# ---------------------------------------------------------------------------
main_agent = None
pii_redactor = None
nemo_guardrails = None


# ---------------------------------------------------------------------------
# Pydantic request / response schemas
# ---------------------------------------------------------------------------
class LoginRequest(BaseModel):
    email: str
    password: str


class ChatCreateRequest(BaseModel):
    chat_name: Optional[str] = None


class ChatSaveRequest(BaseModel):
    conversation: Optional[List[Dict[str, Any]]] = None
    chat_name: Optional[str] = None


class MessageFeedbackRequest(BaseModel):
    message_index: int = Field(ge=1)
    rating: Literal[-1, 1]


class ChatInvokeRequest(BaseModel):
    invoke: Literal["regenerate", "expand", "chat"]
    selected_language: Literal["en", "it", "zh"] = "en"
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
    internal_knowledge: bool = False
    checkpoint: Optional[int] = None
    assistant_answer: Optional[Dict] = None
    chat_name: Optional[str] = None
    socket_id: Optional[str] = None
    approval_id: Optional[str] = None
    workspace_files: Dict[str, str] = Field(default_factory=dict)
    uploaded_files: List[Dict[str, str]] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Lifespan
# ---------------------------------------------------------------------------
@asynccontextmanager
async def lifespan(app: FastAPI):
    """Initialize and clean up chat service resources."""
    global main_agent, pii_redactor, nemo_guardrails
    logger.info("Chat Service starting – initializing core components...")
    main_agent = get_main_agent()
    pii_redactor = get_default_redactor()
    nemo_guardrails = NemoGuardrailsService()
    logger.success("Chat Service ready.")
    yield
    logger.info("Chat Service shutting down.")


# ---------------------------------------------------------------------------
# FastAPI app
# ---------------------------------------------------------------------------
app = FastAPI(
    title="Chat Microservice",
    description="Handles authentication, chat management, and LLM invocations.",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=ORIGINS or ["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
configure_fastapi_metrics(app, "chat-service")


# ---------------------------------------------------------------------------
# Auth helpers
# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# Health
# ---------------------------------------------------------------------------
@app.get("/healthcheck")
async def healthcheck():
    """Return the application health status."""
    return {"healthcheck": "CHAT SERVICE OK"}


@app.get("/")
async def root():
    """Return service information for the root endpoint."""
    return {"service": "chat-microservice", "status": "running"}


# ---------------------------------------------------------------------------
# Login / Logout
# ---------------------------------------------------------------------------
@app.post("/login")
async def login(body: LoginRequest):
    """Authenticate a user and create a session."""
    auth_service_url = os.getenv("AUTH_SERVICE_URL", "http://localhost:8003")
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.post(
                f"{auth_service_url.rstrip('/')}/login",
                json=body.model_dump(),
            )
        if response.status_code == 401:
            raise HTTPException(status_code=401, detail="Invalid email or password.")
        response.raise_for_status()
        return response.json()
    except HTTPException:
        raise
    except httpx.HTTPError as exc:
        logger.error(f"Authentication service request failed: {exc}")
        raise HTTPException(
            status_code=503, detail="Authentication service unavailable."
        ) from exc


@app.get("/login")
async def get_logged_in(user=Depends(require_user)):
    """Return logged in."""
    return user.to_json()


@app.post("/logout")
async def logout(user=Depends(require_user)):
    """End the current user session."""
    logger.info(f"User {user.email} logged out.")
    return JSONResponse(status_code=204, content=None)


# ---------------------------------------------------------------------------
# User tokens
# ---------------------------------------------------------------------------
@app.get("/general/v0/user_token")
async def get_user_tokens(user=Depends(require_user)):
    """Return user tokens."""
    try:
        db_manager = main_agent.get_postgres_connection()
        token_manager = TokenRepo(db_manager=db_manager)
        return token_manager.get_chat_model_status(user.email)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to get token info: {e}")


# ---------------------------------------------------------------------------
# Chat CRUD
# ---------------------------------------------------------------------------
@app.get("/general/v0/chats")
async def list_chats(user=Depends(require_user)):
    """Return the current user chat list."""
    try:
        db_manager = main_agent.get_postgres_connection()
        chat_repo = ChatRepo(db_manager=db_manager)
        conversations = chat_repo.get_all(user_email=user.email)
        chats = [
            {"name": c["_source"]["chat_name"], "id": c["_id"]} for c in conversations
        ]
        return chats
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/general/v0/chats")
async def create_chat(body: ChatCreateRequest, user=Depends(require_user)):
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


@app.get("/general/v0/chats/{chat_id}")
async def get_chat(chat_id: str, user=Depends(require_user)):
    """Return chat."""
    try:
        db_manager = main_agent.get_postgres_connection()
        chat_repo = ChatRepo(db_manager=db_manager)
        return chat_repo.get(user_email=user.email, chat_id=chat_id)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.patch("/general/v0/chats/{chat_id}")
async def save_chat(chat_id: str, body: ChatSaveRequest, user=Depends(require_user)):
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
        resp = chat_repo.save(user.email, chat_id, payload)
        return resp
    except HTTPException:
        raise
    except ValueError as e:
        raise HTTPException(status_code=404, detail="Chat not found.") from e
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.delete("/general/v0/chats/{chat_id}")
async def delete_chat(chat_id: str, user=Depends(require_user)):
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


@app.post("/general/v0/chats/{chat_id}/message-feedback")
async def save_message_feedback(
    chat_id: str,
    body: MessageFeedbackRequest,
    user=Depends(require_user),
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


# ---------------------------------------------------------------------------
# Chat Invocation (main endpoint)
# ---------------------------------------------------------------------------
@app.post("/general/v0/chats/{chat_id}/invoke")
async def invoke_chat(
    chat_id: str, body: ChatInvokeRequest, user=Depends(require_user)
):
    """Invoke the LLM agent pipeline and return the final response."""
    try:
        if not body.user_question:
            raise HTTPException(status_code=400, detail="'user_question' is required.")
        validate_workspace_files(body.workspace_files)
        decode_chat_attachments(body.uploaded_files)

        chat_name_source = body.user_question

        # Guardrails input check
        body.user_question = await nemo_guardrails.check_input(body.user_question)

        # Validate user access
        agent = main_agent
        agent.user = user.email
        db_manager = agent.get_postgres_connection()
        user_repo = UserRepo(db_manager=db_manager)
        token_manager = TokenRepo(db_manager=db_manager)

        model_config = settings.llm_synthesis
        provider = model_config.provider
        if not provider:
            raise ValueError("The configured chat model must specify a provider.")
        _validate_user_access(user, user_repo, token_manager)

        doc_search_allowed = (
            await default_opa_enforcer.check_permission(user, "tool:doc_search")
        ).allowed
        web_search_allowed = (
            await default_opa_enforcer.check_permission(user, "tool:web_search")
        ).allowed

        # Get LLM
        model_manager = ModelManager()
        model_manager.config_log(user.email)
        llm = model_manager.get_model_from_config(model_config)
        vision_llm = model_manager.get_agent_vision_model()

        # Prepare chat context
        chat_manager = agent.get_new_chat_manager()
        chat_repo = ChatRepo(db_manager=db_manager)
        user_message = chat_manager.chat_history_manager._create_user_message(
            user_query=body.user_question
        )
        conversation = chat_repo.get(user_email=user.email, chat_id=chat_id)
        conversation = redact_document_sources(conversation, pii_redactor)

        # Chat history
        messages = conversation.get("messages", [])
        if body.checkpoint:
            messages = messages[: body.checkpoint]
        chat_manager.initialize_chat(chat_history=messages)
        chat_history = chat_manager.get_chat_history()
        chat_history.append(user_message)
        chat_manager.chat_history_manager.set_history(chat_history)

        req_info = {
            "chat_id": chat_id,
            "workflow": body.workflow,
            "chat_history": chat_history,
            "provider": provider,
            "user_roles": user.groups,
            "doc_search": doc_search_allowed,
            "web_search": web_search_allowed,
            "internal_knowledge": body.internal_knowledge,
            "selected_language": body.selected_language,
            "prev_answer": ChatMessage(
                role="assistant",
                content=body.assistant_answer["content"],
                additional_kwargs={"sources": body.assistant_answer["sources"]},
            )
            if body.assistant_answer
            else None,
            "generate_chat_name": not body.chat_name
            or body.chat_name.strip().casefold()
            == "conversation title generation request",
            "chat_name_source": chat_name_source,
            "provided_sources": [],
            "approval_id": body.approval_id,
            "workspace_files": body.workspace_files,
            "uploaded_files": body.uploaded_files,
            "vision_llm": vision_llm,
        }

        # Generate answer
        response_generator = chat_manager.get_answer(llm=llm, req_info=req_info)
        final_response = None
        action_frames = []

        async for response in response_generator:
            if isinstance(response, str):
                continue
            final_resp, status_code = response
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
                continue

            if hasattr(final_resp, "model_dump"):
                final_resp = final_resp.model_dump()
            final_resp = redact_document_sources(final_resp, pii_redactor)
            if isinstance(final_resp, dict) and isinstance(
                final_resp.get("answer"), str
            ):
                answer = await nemo_guardrails.check_output(
                    body.user_question, final_resp["answer"]
                )
                final_resp["answer"] = answer
            if isinstance(final_resp, dict) and action_frames:
                metadata = final_resp.get("metadata") or {}
                metadata["actions"] = action_frames
                final_resp["metadata"] = metadata
            final_response = final_resp

        if final_response is None:
            raise HTTPException(
                status_code=500, detail="Stream ended without a final response."
            )

        return final_response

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


@app.get("/hitl/pending")
async def list_pending_hitl(
    chat_id: Optional[str] = None, current_user=Depends(require_user)
):
    """Return pending human-approval requests."""
    decision = await default_opa_enforcer.check_permission(current_user, "chat:read")
    if not decision.allowed:
        raise HTTPException(status_code=403, detail=decision.reason)
    pending = default_hitl_gate.list_pending(user=current_user.email, chat_id=chat_id)
    return {"pending": [req.model_dump() for req in pending]}


@app.post("/hitl/{approval_id}/approve")
async def approve_hitl(approval_id: str, current_user=Depends(require_user)):
    """Approve a pending human-approval request."""
    req = default_hitl_gate.get_request(approval_id)
    if req is None:
        raise HTTPException(status_code=404, detail="HITL approval request not found.")
    decision = await default_opa_enforcer.check_permission(
        current_user,
        "hitl:approve",
        resource={"requested_by": req.user},
    )
    if not decision.allowed:
        raise HTTPException(status_code=403, detail=decision.reason)
    updated = default_hitl_gate.approve(approval_id, decided_by=current_user.email)
    return updated.model_dump()


@app.post("/hitl/{approval_id}/reject")
async def reject_hitl(
    approval_id: str, reason: Optional[str] = None, current_user=Depends(require_user)
):
    """Reject a pending human-approval request."""
    req = default_hitl_gate.get_request(approval_id)
    if req is None:
        raise HTTPException(status_code=404, detail="HITL approval request not found.")
    decision = await default_opa_enforcer.check_permission(
        current_user,
        "hitl:reject",
        resource={"requested_by": req.user},
    )
    if not decision.allowed:
        raise HTTPException(status_code=403, detail=decision.reason)
    updated = default_hitl_gate.reject(
        approval_id, decided_by=current_user.email, reason=reason
    )
    return updated.model_dump()


def _validate_user_access(current_user, user_repo: UserRepo, token_manager: TokenRepo):
    """Check trial status and token limits."""
    user_info = user_repo.get(current_user.id)

    expiration_date = datetime.strptime(
        user_info.expiring_date_trial, DATE_FORMAT
    ).date()
    if expiration_date < date.today():
        raise PermissionError("Your trial period has expired!")

    model_status = token_manager.get_chat_model_status(current_user.email)
    if model_status["total_tokens_timeframe"] >= user_info.tot_token_limit:
        raise PermissionError("Overall tokens limit reached!")
    chat_model = model_status["chat_model"]
    if chat_model["tot_tokens_timeframe"] >= chat_model["tokens_limit"]:
        raise PermissionError(f"Tokens limit reached for model {chat_model['model']}!")


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "src.features.rag.chat.app:app",
        host="0.0.0.0",
        port=PORT,
        reload=False,
        log_level="info",
    )
