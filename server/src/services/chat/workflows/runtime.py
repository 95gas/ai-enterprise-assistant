import asyncio
from functools import wraps
from typing import Any, AsyncIterator

from pydantic import BaseModel, ConfigDict


class Event(BaseModel):
    model_config = ConfigDict(extra="allow")


class StartEvent(Event):
    pass


class StopEvent(Event):
    pass


class Context:
    def __init__(self, events: asyncio.Queue) -> None:
        """Initialize the Context instance."""
        self._events = events

    def write_event_to_stream(self, event: Event) -> None:
        """Write event to stream."""
        self._events.put_nowait(event)


def step(function):
    """Execute one workflow step."""
    return function


class Workflow:
    def __init__(self, timeout: float | None = None, **kwargs: Any) -> None:
        """Initialize the Workflow instance."""
        self.timeout = timeout

    def run(self, **kwargs: Any) -> "WorkflowHandler":
        """Run the requested value."""
        return WorkflowHandler(self, kwargs)


class WorkflowHandler:
    def __init__(self, workflow: Workflow, kwargs: dict[str, Any]) -> None:
        """Initialize the WorkflowHandler instance."""
        self._events: asyncio.Queue = asyncio.Queue()
        self._finished = object()
        self._task = asyncio.create_task(self._execute(workflow, kwargs))

    async def _execute(self, workflow: Workflow, kwargs: dict[str, Any]):
        """Execute the requested value."""
        try:
            return await workflow.run_agent(Context(self._events), StartEvent(**kwargs))
        finally:
            self._events.put_nowait(self._finished)

    async def stream_events(self) -> AsyncIterator[Event]:
        """Stream events."""
        while True:
            event = await self._events.get()
            if event is self._finished:
                break
            yield event

    def __await__(self):
        """Make the runtime result awaitable."""
        return self._task.__await__()
