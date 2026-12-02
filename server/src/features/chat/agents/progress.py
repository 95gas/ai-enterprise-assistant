import uuid
from typing import Optional

from src.features.chat.workflows.events import StreamingEvent
from src.features.chat.workflows.runtime import Context


class ProgressMixin:
    @staticmethod
    def _progress(
        ctx: Context,
        progress_id: str,
        phase: str,
        tool_name: str,
        label: str,
        message: str,
        duration_ms: Optional[int] = None,
    ) -> None:
        """Emit a progress update for the current agent operation."""
        ctx.write_event_to_stream(
            StreamingEvent(
                progress_id=progress_id,
                progress_phase=phase,
                progress_agent="Orchestrator",
                progress_tool_name=tool_name,
                progress_label=label,
                progress_message=message,
                duration_ms=duration_ms,
            )
        )
