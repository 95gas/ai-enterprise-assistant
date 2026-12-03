from typing import Any, Literal

from pydantic import BaseModel, Field


class LoginRequest(BaseModel):
    email: str
    password: str


class ChatCreateRequest(BaseModel):
    chat_name: str | None = None


class ChatSaveRequest(BaseModel):
    conversation: list[dict[str, Any]] | None = None
    chat_name: str | None = None


class MessageFeedbackRequest(BaseModel):
    message_index: int = Field(ge=1)
    rating: Literal[-1, 1]


class ChatInvokeRequest(BaseModel):
    invoke: Literal["regenerate", "expand", "chat"]
    selected_language: Literal["en", "it", "zh"] = "en"
    user_question: str
    internal_knowledge: bool = False
    checkpoint: int | None = None
    assistant_answer: dict | None = None
    chat_name: str | None = None
    socket_id: str | None = None
    approval_id: str | None = None
    workspace_files: dict[str, str] = Field(default_factory=dict)
    uploaded_files: list[dict[str, str]] = Field(default_factory=list)
