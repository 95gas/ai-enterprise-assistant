import time
import uuid
from typing import Protocol

from src.features.rag.chat.shared.agent_runtime.runtime import Context, Event


class ProgressEvent(Event):
    id: str
    phase: str
    tool_name: str
    label: str
    message: str
    duration_ms: int | None = None
    detail: str | None = None


class AnswerChunkEvent(Event):
    text: str


class ProgressReporter(Protocol):
    def start(
        self, tool_name: str, label: str, message: str, *, detail: str | None = None
    ) -> str:
        """Emit a start event and return its correlation ID."""
        ...

    def complete(
        self,
        progress_id: str,
        tool_name: str,
        label: str,
        message: str,
        *,
        detail: str | None = None,
    ) -> None:
        """Emit a completion event for a previously started operation."""
        ...

    def error(
        self,
        progress_id: str,
        tool_name: str,
        label: str,
        message: str,
        *,
        detail: str | None = None,
    ) -> None:
        """Emit an error event for a previously started operation."""
        ...

    def awaiting_approval(
        self,
        progress_id: str,
        tool_name: str,
        label: str,
        message: str,
        *,
        detail: str | None = None,
    ) -> None:
        """Emit a non-error event while waiting for user approval."""
        ...


class ContextProgressReporter:
    def __init__(self, context: Context) -> None:
        """Create a progress reporter that writes events to the agent context."""
        self._context = context
        self._started: dict[str, float] = {}

    def start(
        self, tool_name: str, label: str, message: str, *, detail: str | None = None
    ) -> str:
        """Emit a start event and retain its timestamp for duration reporting."""
        progress_id = str(uuid.uuid4())
        self._started[progress_id] = time.perf_counter()
        self._context.write_event_to_stream(
            ProgressEvent(
                id=progress_id,
                phase="start",
                tool_name=tool_name,
                label=label,
                message=message,
                detail=detail,
            )
        )
        return progress_id

    def complete(
        self,
        progress_id: str,
        tool_name: str,
        label: str,
        message: str,
        *,
        detail: str | None = None,
    ) -> None:
        """Emit a completion event with the elapsed operation duration."""
        self._emit("complete", progress_id, tool_name, label, message, detail=detail)

    def error(
        self,
        progress_id: str,
        tool_name: str,
        label: str,
        message: str,
        *,
        detail: str | None = None,
    ) -> None:
        """Emit an error event with the elapsed operation duration."""
        self._emit("error", progress_id, tool_name, label, message, detail=detail)

    def awaiting_approval(
        self,
        progress_id: str,
        tool_name: str,
        label: str,
        message: str,
        *,
        detail: str | None = None,
    ) -> None:
        """Emit an approval-wait event without marking the operation failed."""
        self._emit(
            "awaiting_approval",
            progress_id,
            tool_name,
            label,
            message,
            detail=detail,
        )

    def _emit(
        self,
        phase: str,
        progress_id: str,
        tool_name: str,
        label: str,
        message: str,
        *,
        detail: str | None = None,
    ) -> None:
        """Write a progress event and clear its start timestamp."""
        started = self._started.pop(progress_id, None)
        duration_ms = (
            int((time.perf_counter() - started) * 1000) if started is not None else None
        )
        self._context.write_event_to_stream(
            ProgressEvent(
                id=progress_id,
                phase=phase,
                tool_name=tool_name,
                label=label,
                message=message,
                duration_ms=duration_ms,
                detail=detail,
            )
        )
