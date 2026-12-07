from dataclasses import dataclass, field
from enum import Enum
from typing import Any, List, Optional


class MessageRole(str, Enum):
    SYSTEM = "system"
    USER = "user"
    ASSISTANT = "assistant"
    TOOL = "tool"


@dataclass
class ImageBlock:
    image: Any
    detail: Optional[str] = None


@dataclass
class ChatMessage:
    role: MessageRole | str
    content: Any = ""
    blocks: List[Any] = field(default_factory=list)
    additional_kwargs: dict[str, Any] = field(default_factory=dict)
