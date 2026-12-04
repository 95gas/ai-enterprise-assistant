"""Socket.IO event publishing shared by the API and worker processes."""

from urllib.parse import quote

from flask_socketio import SocketIO

from config.settings import SettingsManager

settings = SettingsManager.get_instance().get_settings()


def _redis_url() -> str:
    """Return the configured Redis connection URL."""
    if settings.redis.url:
        return settings.redis.url

    auth = (
        f":{quote(settings.redis.password, safe='')}@"
        if settings.redis.password
        else ""
    )
    return (
        f"redis://{auth}{settings.redis.host}:{settings.redis.port}/{settings.redis.db}"
    )


_socketio_emitter: SocketIO | None = None


def emit_document_progress(
    socket_id: str | None,
    *,
    stage: str,
    filename: str,
    source_id: str | None = None,
    chunks_count: int | None = None,
    page_index: int | None = None,
    page_count: int | None = None,
    error: str | None = None,
) -> None:
    """Publish a document-stage update to the uploading browser socket only."""
    global _socketio_emitter
    if not socket_id:
        return

    if _socketio_emitter is None:
        _socketio_emitter = SocketIO(message_queue=_redis_url())

    payload = {
        "stage": stage,
        "filename": filename,
        "source_id": source_id,
        "chunks_count": chunks_count,
        "page_index": page_index,
        "page_count": page_count,
        "error": error,
    }
    _socketio_emitter.emit("docs-progress", payload, namespace="/", to=socket_id)
