from types import SimpleNamespace

import pytest

from src.common import realtime
from src.services.chat.agents.base_agent import AgentStream, BaseAgentWorkflow


def test_document_progress_is_sent_to_the_requesting_socket(monkeypatch):
    emitted = []

    class FakeSocketIO:
        def emit(self, event, payload, **kwargs):
            emitted.append((event, payload, kwargs))

    monkeypatch.setattr(realtime, "_socketio_emitter", FakeSocketIO())

    realtime.emit_document_progress(
        "socket-123",
        stage="chunking",
        filename="manual.pdf",
        source_id="source-123",
        chunks_count=4,
    )

    assert emitted == [
        (
            "docs-progress",
            {
                "stage": "chunking",
                "filename": "manual.pdf",
                "source_id": "source-123",
                "chunks_count": 4,
                "error": None,
            },
            {"namespace": "/", "to": "socket-123"},
        )
    ]


def test_document_progress_without_a_socket_does_not_create_an_emitter(monkeypatch):
    monkeypatch.setattr(realtime, "_socketio_emitter", None)

    realtime.emit_document_progress(
        None,
        stage="queued",
        filename="manual.pdf",
    )

    assert realtime._socketio_emitter is None


@pytest.mark.asyncio
async def test_only_answer_agent_text_is_forwarded_to_the_chat_stream():
    class FakeHandler:
        async def stream_events(self):
            yield AgentStream(step="private tool plan")
            yield AgentStream(msg="A moderated answer prefix")

        def __await__(self):
            async def completed():
                return None

            return completed().__await__()

    events = []
    context = SimpleNamespace(write_event_to_stream=events.append)
    workflow = SimpleNamespace(curr_stream="")

    await BaseAgentWorkflow.stream_agent(
        workflow,
        ctx=context,
        handler=FakeHandler(),
        agent_name="ResearchAgent",
    )
    assert events == []

    await BaseAgentWorkflow.stream_agent(
        workflow,
        ctx=context,
        handler=FakeHandler(),
        agent_name="AnswerAgent",
    )
    assert len(events) == 1
    assert events[0].msg == "A moderated answer prefix"
    assert events[0].is_answer is True
