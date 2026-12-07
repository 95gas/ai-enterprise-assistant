from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel

from src.domain.knowledge.source import Source


class Metadata(BaseModel):
    input_tokens: int
    output_tokens: int
    llm_model: str
    chat_name: str | None


class Response(BaseModel):
    response: str
    sources: list[Source]
    metadata: Metadata


@dataclass(frozen=True)
class AgentProgress:
    id: str
    phase: Literal["start", "complete", "error", "awaiting_approval"]
    tool_name: str
    label: str
    message: str
    language: Literal["en", "it", "zh"]
    duration_ms: int | None = None
    detail: str | None = None
