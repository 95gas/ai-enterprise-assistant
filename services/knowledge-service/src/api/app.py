"""Standalone FastAPI application for knowledge and document operations."""

import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from config.settings import SettingsManager
from src.features.rag.knowledge.api.common import logger
from src.features.rag.knowledge.api.routes.documents import router as documents_router
from src.features.rag.knowledge.api.routes.ingestion import router as ingestion_router
from src.features.rag.knowledge.api.routes.retrieval import router as retrieval_router
from src.features.rag.knowledge.dependencies import get_main_agent
from src.features.temporal.client import TemporalMicroserviceClient
from src.features.temporal.config import temporal_enabled
from src.shared.telemetry import configure_fastapi_metrics

settings = SettingsManager.get_instance().get_settings()
ORIGINS = settings.system.allowed_origins
PORT = int(os.getenv("KNOWLEDGE_SERVICE_PORT", "8002"))


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Initialize and clean up knowledge service resources."""
    logger.info("RAG Service starting – initializing core components...")
    app.state.main_agent = get_main_agent()
    app.state.temporal_client = TemporalMicroserviceClient()
    logger.success("RAG Service ready.")
    yield
    logger.info("RAG Service shutting down.")


app = FastAPI(
    title="Knowledge Service",
    description="Handles document APIs, ingestion workflow submission, and retrieval.",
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
configure_fastapi_metrics(app, "knowledge-service")


@app.get("/healthcheck")
async def healthcheck():
    """Return the application health status."""
    return {"healthcheck": "RAG SERVICE OK"}


@app.get("/")
async def root():
    """Return service information for the root endpoint."""
    return {
        "service": "rag-microservice",
        "status": "running",
        "temporal_enabled": temporal_enabled(),
    }


app.include_router(documents_router)
app.include_router(retrieval_router)
app.include_router(ingestion_router)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "src.features.rag.knowledge.api.app:app",
        host="0.0.0.0",
        port=PORT,
        reload=False,
        log_level="info",
    )
