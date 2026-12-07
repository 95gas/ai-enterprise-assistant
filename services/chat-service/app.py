"""Standalone FastAPI application for chat operations."""

import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, WebSocket
from fastapi.middleware.cors import CORSMiddleware

from config.settings import SettingsManager
from features.rag.chat.api.common import logger
from features.rag.chat.api.routes.auth import router as auth_router
from features.rag.chat.api.routes.chats import router as chats_router
from features.rag.chat.api.routes.hitl import router as hitl_router
from features.rag.chat.api.routes.google_workspace import router as google_workspace_router
from features.rag.chat.api.routes.system import router as system_router
from src.features.rag.knowledge.dependencies import get_main_agent
from src.shared.privacy.nemo_guardrails import NemoGuardrailsService
from src.shared.privacy.pii_redactor import get_default_redactor
from src.shared.telemetry import configure_fastapi_metrics
from src.features.rag.chat.tools.local_agent_bridge import (
    local_filesystem_agent_registry,
)

settings = SettingsManager.get_instance().get_settings()
ORIGINS = settings.system.allowed_origins
PORT = int(os.getenv("CHAT_SERVICE_PORT", "8001"))


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Initialize and clean up chat service resources."""
    logger.info("Chat Service starting – initializing core components...")
    app.state.main_agent = get_main_agent()
    app.state.pii_redactor = get_default_redactor()
    app.state.nemo_guardrails = NemoGuardrailsService()
    logger.success("Chat Service ready.")
    yield
    logger.info("Chat Service shutting down.")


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

app.include_router(system_router)
app.include_router(auth_router)
app.include_router(chats_router)
app.include_router(hitl_router)
app.include_router(google_workspace_router)


@app.websocket("/filesystem/agent")
async def filesystem_agent_websocket(websocket: WebSocket) -> None:
    """Accept a local agent's outbound connection for Harness workspace operations."""
    await local_filesystem_agent_registry.serve(websocket)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "src.features.rag.chat.app:app",
        host="0.0.0.0",
        port=PORT,
        reload=False,
        log_level="info",
    )
