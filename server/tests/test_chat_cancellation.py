import asyncio
from threading import Event

import pytest

from api.conversation import ChatExecutionCancelled, _next_response_or_cancel


def test_response_iteration_stops_when_cancel_event_is_set():
    async def stalled_response():
        await asyncio.Event().wait()
        yield "unreachable"

    async def run():
        cancel_event = Event()
        next_response = asyncio.create_task(
            _next_response_or_cancel(stalled_response().__aiter__(), cancel_event)
        )
        await asyncio.sleep(0.15)
        cancel_event.set()
        with pytest.raises(ChatExecutionCancelled):
            await next_response

    asyncio.run(run())
