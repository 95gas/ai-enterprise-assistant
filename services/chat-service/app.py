"""Standalone FastAPI application for chat operations."""

import asyncio
import os
from contextlib import asynccontextmanager

from config.settings import SettingsManager
from fastapi import FastAPI, WebSocket
from fastapi.middleware.cors import CORSMiddleware
from features.rag.chat.api.common import logger
from features.rag.chat.api.routes.auth import router as auth_router
from features.rag.chat.api.routes.chats import router as chats_router
from features.rag.chat.api.routes.google_workspace import (
    router as google_workspace_router,
)
from features.rag.chat.api.routes.hitl import router as hitl_router
from features.rag.chat.api.routes.system import router as system_router
from src.features.rag.chat.agents.code_agent_config import is_code_agent_enabled
from src.features.rag.chat.agents.smolagents_code_agent import default_sandbox_pool
from src.features.rag.chat.tools.local_agent_bridge import (
    local_filesystem_agent_registry,
)
from src.features.rag.knowledge.dependencies import get_main_agent
from src.shared.privacy.nemo_guardrails import NemoGuardrailsService
from src.shared.privacy.pii_redactor import get_default_redactor
from src.shared.telemetry import configure_fastapi_metrics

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
    warm_pool_enabled = os.getenv(
        "SMOLAGENTS_DOCKER_WARM_POOL_ENABLED", "false"
    ).strip().lower() in {"1", "true", "yes"}
    if is_code_agent_enabled() and warm_pool_enabled:
        try:
            warmed = await asyncio.to_thread(default_sandbox_pool.start, 60)
            if warmed:
                logger.success("Python sandbox warm pool is ready.")
            else:
                logger.warning(
                    "Python sandbox warmup did not finish; it will warm on demand."
                )
        except Exception as exc:
            logger.warning(f"Python sandbox warmup failed; it will retry on demand: {exc}")
    logger.success("Chat Service ready.")
    yield
    await asyncio.to_thread(default_sandbox_pool.close)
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
configure_fastapi_metrics(app, "chat-service", trace_requests=True)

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
