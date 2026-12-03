from dataclasses import dataclass, field
from typing import Any, AsyncGenerator, Dict, List, Optional

from config.settings import SettingsManager
from src.shared.connectors.neo4j.manager import Neo4jDBManager
from src.shared.connectors.postgres.base import PostgresManager
from src.shared.logging.logger import DebugLogger
from src.shared.models.messages import ChatMessage
from src.domain.knowledge.nodes import SimilarityPostprocessor
from features.rag.chat.components.chat_history import ChatHistoryManager
from features.rag.chat.workflows.qa_manager import QAManager
from features.rag.chat.schemas.schemas import AgentProgress, Response, Source
from features.rag.knowledge_retrieval.vector_retrieval import VectorKnowledgeRetrieval

settings = SettingsManager.get_instance().get_settings()

CHAT_HISTORY_BUFFER_SIZE = settings.CHAT_HISTORY_BUFFER_SIZE


@dataclass
class ChatManager:
    """Manage chat history and answer generation for one chat session."""

    vector_retrieval: VectorKnowledgeRetrieval
    db_manager_neo4j: Neo4jDBManager
    db_manager: PostgresManager
    similarity_postprocessor: SimilarityPostprocessor = field(
        default_factory=lambda: SimilarityPostprocessor(similarity_cutoff=0)
    )
    chat_history_manager: Optional[ChatHistoryManager] = field(
        init=False,
        default=None,
    )
    logger: DebugLogger = field(default_factory=DebugLogger)
    qa_manager: Optional[QAManager] = field(init=False, default=None)
    user: Optional[str] = field(init=True, default=None)
    chat_name: Optional[int] = field(init=False, default=None)

    def __post_init__(self) -> None:
        """Initialize session collaborators."""
        self.logger.set_user(user=self.user)
        self.logger.set_main_feature(main_feature="CHAT")
        self.logger.set_class_name(self.__class__.__name__)
        self.logger.info("Initializing ChatManager...")
        self.chat_history_manager = ChatHistoryManager(
            buffer_size=CHAT_HISTORY_BUFFER_SIZE,
            user=self.user,
        )
        self.logger.success("ChatManager initialized successfully.")

    def get_chat_history(self) -> List[ChatMessage]:
        """Return the current chat history."""
        self.logger.info("Retrieving chat history...")
        return self.chat_history_manager.get_history()

    def initialize_chat(self, chat_history: List[ChatMessage]) -> None:
        """Initialize chat history and the question-answer manager."""
        self.logger.info("Initializing chat session...")
        self.initialize_chat_history(chat_history)
        self.qa_manager = QAManager(
            db_manager_neo4j=self.db_manager_neo4j,
            db_manager=self.db_manager,
            user=self.user,
        )
        self.logger.success("Chat session initialized successfully.")

    def initialize_chat_history(self, chat_history: List[ChatMessage]) -> None:
        """Initialize the bounded chat history."""
        try:
            self.logger.info(
                f"Initializing chat history with {len(chat_history)} messages."
            )
            self.chat_history_manager.initialize_history(chat_history)
            self.logger.success("Chat history initialized successfully.")
        except Exception as e:
            self.logger.error(f"Error initializing chat history: {e}", exc_info=True)
            raise

    async def get_answer(
        self,
        llm: Any,
        req_info: Optional[Dict[str, Any]] = None,
    ) -> AsyncGenerator[Any, None]:
        """Yield answer events and the final formatted response."""
        self.logger.info("Getting answer...")
        if self.qa_manager is None:
            raise RuntimeError("Chat session has not been initialized")

        async for response in self.qa_manager.invoke(
            llm=llm,
            req_info=req_info or {},
        ):
            if isinstance(response, AgentProgress):
                yield response, 200
            elif isinstance(response, str):
                yield response
            elif isinstance(response, Response):
                yield (
                    {
                        "answer": str(response.response),
                        "sources": self.format_sources(response.sources),
                        "metadata": response.metadata,
                    },
                    200,
                )
            else:
                yield response, 200

    @staticmethod
    def format_sources(sources: List[Source]) -> List[Dict[str, Any]]:
        """Group and sort source references by file and reference ID."""
        if not sources:
            return []
        grouped_sources = {}
        for source_model in sources:
            source = source_model.model_dump()
            filename = source.pop("filename")
            source_type = source["type"]
            source.pop("text", None)

            if filename not in grouped_sources:
                grouped_sources[filename] = {
                    "type": source_type,
                    "filename": filename,
                    "references": [],
                }
            grouped_sources[filename]["references"].append(source)

        sorted_list = sorted(
            grouped_sources.values(),
            key=lambda item: (
                item["type"].lower(),
                item["filename"].lower(),
            ),
        )
        for entry in sorted_list:
            entry["references"] = sorted(
                entry["references"],
                key=lambda item: item["reference_id"],
            )
        return sorted_list
