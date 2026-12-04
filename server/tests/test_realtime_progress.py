import asyncio

from src.features.rag.chat.shared.agent_runtime.events import (
    ContextProgressReporter,
    ProgressEvent,
)
from src.features.rag.chat.shared.agent_runtime.runtime import Context
from src.shared import realtime


def test_document_progress_is_sent_to_the_requesting_socket(monkeypatch):
    """Test that document progress is sent to the requesting socket."""
    emitted = []

    class FakeSocketIO:
        def emit(self, event, payload, **kwargs):
            """Record the emitted socket event."""
            emitted.append((event, payload, kwargs))

    monkeypatch.setattr(realtime, "_socketio_emitter", FakeSocketIO())

    realtime.emit_document_progress(
        "socket-123",
        stage="chunking",
        filename="manual.pdf",
        source_id="source-123",
        chunks_count=4,
        page_index=1,
        page_count=3,
    )

    assert emitted == [
        (
            "docs-progress",
            {
                "stage": "chunking",
                "filename": "manual.pdf",
                "source_id": "source-123",
                "chunks_count": 4,
                "page_index": 1,
                "page_count": 3,
                "error": None,
            },
            {"namespace": "/", "to": "socket-123"},
        )
    ]


def test_document_progress_without_a_socket_does_not_create_an_emitter(monkeypatch):
    """Test that document progress without a socket does not create an emitter."""
    monkeypatch.setattr(realtime, "_socketio_emitter", None)
    realtime.emit_document_progress(None, stage="queued", filename="manual.pdf")
    assert realtime._socketio_emitter is None


def test_agent_streams_only_concise_user_safe_progress():
    """Test that agent streams only concise user safe progress."""
    context = Context(asyncio.Queue())
    reporter = ContextProgressReporter(context)
    progress_id = reporter.start(
        "search_docs", "Document search", "Searching authorized documents"
    )
    reporter.complete(
        progress_id, "search_docs", "Document search", "Found 2 relevant sources"
    )
    events = [context.events.get_nowait(), context.events.get_nowait()]

    assert len(events) == 2
    assert isinstance(events[0], ProgressEvent)
    assert events[0].tool_name == "search_docs"
    assert events[0].phase == "start"
    assert events[1].phase == "complete"
