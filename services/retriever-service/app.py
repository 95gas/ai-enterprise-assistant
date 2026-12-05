"""Compatibility entry point for the knowledge service."""

from src.features.rag.knowledge.api.app import PORT, app, lifespan

__all__ = ["app", "lifespan"]


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "src.features.rag.knowledge.api.app:app",
        host="0.0.0.0",
        port=PORT,
        reload=False,
        log_level="info",
    )
