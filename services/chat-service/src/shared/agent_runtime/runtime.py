import asyncio
from collections.abc import AsyncIterator
from typing import Any

from pydantic import BaseModel, ConfigDict


class Event(BaseModel):
    model_config = ConfigDict(extra="allow")


class StartEvent(Event):
    pass


class StopEvent(Event):
    pass


class Context:
    def __init__(self, events: asyncio.Queue) -> None:
        """Create an event context backed by the supplied asynchronous queue."""
        self._events = events

    @property
    def events(self) -> asyncio.Queue:
        """Return the queue used to deliver agent events."""
        return self._events

    def write_event_to_stream(self, event: Event) -> None:
        """Enqueue an event for consumers of this agent run."""
        self._events.put_nowait(event)


class AgentRuntime:
    def run(self, *, context: Context | None = None, **kwargs: Any) -> "AgentRun":
        """Start the agent and return a handle for streaming and awaiting results."""
        return AgentRun(self, kwargs, context=context)

    async def run_agent(self, ctx: Context, ev: StartEvent) -> StopEvent:
        """Execute the agent's work; subclasses must implement this method."""
        raise NotImplementedError


class AgentRun:
    def __init__(
        self,
        agent: AgentRuntime,
        kwargs: dict[str, Any],
        context: Context | None = None,
    ) -> None:
        """Schedule an agent execution and initialize its event stream."""
        self._context = context or Context(asyncio.Queue())
        self._events = self._context.events
        self._finished = object()
        self._task = asyncio.create_task(self._execute(agent, kwargs))

    async def _execute(self, agent: AgentRuntime, kwargs: dict[str, Any]):
        """Run the agent and signal stream completion even when it fails."""
        try:
            return await agent.run_agent(self._context, StartEvent(**kwargs))
        finally:
            self._events.put_nowait(self._finished)

    async def stream_events(self) -> AsyncIterator[Event]:
        """Yield queued events until the agent execution has completed."""
        while True:
            event = await self._events.get()
            if event is self._finished:
                break
            yield event

    def __await__(self):
        """Make the run handle awaitable for its final agent result."""
        return self._task.__await__()
