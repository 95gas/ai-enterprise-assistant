import asyncio
from threading import Event, Thread

import pytest

from src.api.conversation import (
    ChatExecutionCancelled,
    _active_chat_cancellations,
    _active_chat_completions,
    _active_chat_tasks,
    _cancel_active_chat,
    _next_response_or_cancel,
)


def test_cancel_waits_for_active_response_to_finish(monkeypatch):
    """Test that cancel waits for active response to finish."""
    key = ("user@example.com", "chat-1")
    cancel_event = Event()
    completion_event = Event()
    monkeypatch.setitem(_active_chat_cancellations, key, cancel_event)
    monkeypatch.setitem(_active_chat_completions, key, completion_event)
    result = []

    cancellation = Thread(target=lambda: result.append(_cancel_active_chat(key)))
    cancellation.start()

    assert cancel_event.wait(timeout=1)
    assert cancellation.is_alive()
    completion_event.set()
    cancellation.join(timeout=1)

    assert result == [(True, True)]


def test_cancel_dispatches_cancellation_to_the_active_async_task(monkeypatch):
    """Test that cancel dispatches cancellation to the active async task."""
    key = ("user@example.com", "chat-2")
    cancel_event = Event()
    completion_event = Event()
    completion_event.set()
    cancelled = []

    class FakeLoop:
        def is_closed(self):
            """Return whether the fake event loop is closed."""
            return False

        def call_soon_threadsafe(self, callback):
            """Run the callback in the fake event loop."""
            callback()

    class FakeTask:
        def cancel(self):
            """Mark the fake task as cancelled."""
            cancelled.append(True)

    monkeypatch.setitem(_active_chat_cancellations, key, cancel_event)
    monkeypatch.setitem(_active_chat_completions, key, completion_event)
    monkeypatch.setitem(_active_chat_tasks, key, (FakeLoop(), FakeTask()))

    assert _cancel_active_chat(key) == (True, True)
    assert cancel_event.is_set()
    assert cancelled == [True]


def test_response_iteration_stops_when_cancel_event_is_set():
    """Test that response iteration stops when cancel event is set."""

    async def stalled_response():
        """Yield responses until the cancellation event is set."""
        await asyncio.Event().wait()
        yield "unreachable"

    async def run():
        """Run the fake response generator."""
        cancel_event = Event()
        next_response = asyncio.create_task(
            _next_response_or_cancel(stalled_response().__aiter__(), cancel_event)
        )
        await asyncio.sleep(0.15)
        cancel_event.set()
        with pytest.raises(ChatExecutionCancelled):
            await next_response

    asyncio.run(run())
