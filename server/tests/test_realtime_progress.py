from types import SimpleNamespace

from src.shared import realtime
from features.rag.chat.agents.orchestrator import OrchestratorAgent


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
    events = []
    OrchestratorAgent._progress(
        SimpleNamespace(write_event_to_stream=events.append),
        progress_id="progress-1",
        phase="complete",
        tool_name="search_docs",
        label="Document search",
        message="Found 2 relevant sources",
    )

    assert len(events) == 1
    assert events[0].progress_tool_name == "search_docs"
    assert events[0].progress_message == "Found 2 relevant sources"
    assert events[0].msg is None
