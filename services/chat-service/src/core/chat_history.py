from typing import Any

from pydantic import ValidationError

from config.settings import SettingsManager
from features.rag.chat.schemas.schemas import Source
from src.shared.logging.logger import DebugLogger
from src.shared.models.messages import ChatMessage, MessageRole
from src.shared.models.tokenizer import TokenCounter

settings = SettingsManager.get_instance().get_settings()
CHAT_HISTORY_BUFFER_SIZE = settings.CHAT_HISTORY_BUFFER_SIZE


class ChatHistoryManager:
    def __init__(
        self,
        buffer_size: int | None = None,
        user: str | None = None,
        logger: DebugLogger | None = None,
    ) -> None:
        """Initialize chat history storage and its token-budget limit."""
        self.logger = logger or DebugLogger(
            user=user, class_name=self.__class__.__name__, main_feature="CHAT"
        )
        self.chat_history: list[ChatMessage] = []
        self.buffer_size = buffer_size or CHAT_HISTORY_BUFFER_SIZE

    def _create_user_message(self, user_query: str) -> ChatMessage:
        """Create a chat-history message for the user's current query."""
        return ChatMessage(content=user_query, role=MessageRole.USER)

    def set_history(self, messages: list[ChatMessage] | None) -> None:
        """Replace the current chat history with the supplied messages."""
        self.chat_history = list(messages or [])

    def get_history(self) -> list[ChatMessage]:
        """Return the current bounded chat history."""
        return self.chat_history

    def initialize_history(
        self, messages: list[dict[str, Any] | ChatMessage] | None = None
    ) -> None:
        """Normalize and trim stored messages to the configured token budget."""
        tokenizer = TokenCounter(
            logger=DebugLogger(
                user=self.logger.user,
                class_name=self.__class__.__name__,
                main_feature="DOC",
            ),
            provider=settings.llm_synthesis.provider or "openai",
            model_name=settings.llm_synthesis.model_name,
        )
        converted = [
            self.message_to_chat_message(message) for message in messages or []
        ]
        self.set_history(
            self.apply_buffer_to_entire_chat_history(
                converted, tokenizer, self.buffer_size
            )
        )

    @staticmethod
    def apply_buffer_to_entire_chat_history(
        entire_chat_history: list[ChatMessage],
        tokenizer: TokenCounter | None = None,
        buffer_size: int | None = None,
    ) -> list[ChatMessage]:
        """Keep the newest messages that fit within the requested token budget."""
        counting_fn = (
            tokenizer.count if tokenizer else (lambda message: len(str(message)) // 4)
        )
        max_tokens = buffer_size or CHAT_HISTORY_BUFFER_SIZE
        total_tokens = 0
        bounded = []
        for message in reversed(entire_chat_history):
            total_tokens += counting_fn(str(message))
            if total_tokens >= max_tokens:
                break
            bounded.insert(0, message)
        return bounded

    def message_to_chat_message(
        self, message: dict[str, Any] | ChatMessage
    ) -> ChatMessage:
        """Convert a stored message and its source metadata to a chat message."""
        if isinstance(message, dict):
            additional_kwargs = {}
            if message.get("sources"):
                flattened = []
                for entry in message["sources"]:
                    for reference in entry.get("references", []):
                        source = dict(reference)
                        source["filename"] = entry.get("filename")
                        source["type"] = entry.get("type")
                        try:
                            flattened.append(
                                Source(**source).model_dump(exclude_none=True)
                            )
                        except ValidationError as error:
                            self.logger.error(
                                f"Error creating Source instance: {error}"
                            )
                additional_kwargs["sources"] = flattened
            return ChatMessage(
                role=message["role"],
                content=message["content"],
                additional_kwargs=additional_kwargs,
            )
        if not isinstance(message, ChatMessage):
            raise TypeError(f"Message type not recognized: {type(message)}")
        return message
