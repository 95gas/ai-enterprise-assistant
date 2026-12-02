from typing import Literal, Union

from pydantic import BaseModel

from src.features.chat.workflows.runtime import Event


class Summary(BaseModel):
    summary: str
    assessment: Literal["STOP", "CONTINUE"]


class StreamingEvent(Event):
    """Progress or answer text emitted by a chat workflow."""

    msg: Union[str, None] = None
    progress_id: Union[str, None] = None
    progress_phase: Union[str, None] = None
    progress_agent: Union[str, None] = None
    progress_tool_name: Union[str, None] = None
    progress_label: Union[str, None] = None
    progress_message: Union[str, None] = None
    progress_detail: Union[str, None] = None
    duration_ms: Union[int, None] = None
    is_answer: bool = False


class FinalAnswerEvent(Event):
    pass
