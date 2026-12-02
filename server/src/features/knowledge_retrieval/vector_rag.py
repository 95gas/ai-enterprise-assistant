from typing import Optional

from src.domain.knowledge.vector.manager import VectorManager
from src.shared.connectors.neo4j.manager import Neo4jDBManager
from src.features.knowledge_retrieval.base import RAG
from config.settings import SettingsManager

settings = SettingsManager.get_instance().get_settings()


class VectorRAG(RAG):
    """
    A specialized implementation of the Retrieval-Augmented Generation (RAG) pipeline
    that focuses on vector-based document retrieval.

    This class integrates vector-based storage and retrieval functionality, supporting
    efficient query execution and management of vector embeddings.
    """

    def __init__(self, db_manager: Optional[Neo4jDBManager] = None) -> None:
        """
        Initializes the VectorRAG pipeline by setting up components for vector-based retrieval.
        """
        self.embedding_dimensions = settings.embedder.embedding_dimensions
        super().__init__(db_manager=db_manager)

    def _initialize_managers(self) -> None:
        """
        Configures the vector manager and its associated storage context.

        This method sets up the vector store and initializes the vector manager,
        enabling efficient storage, retrieval, and management of vector embeddings.

        :raises Exception:
            Logs any errors encountered during the initialization process.
        """
        try:
            self.logger.info("Initializing vector manager...")

            # Create the vector store and its associated storage context
            vector_store = self.db_manager.create_vector_store(
                embedding_dimensions=self.embedding_dimensions
            )
            self.knowledge_manager = VectorManager(vector_store)

            self.logger.success("Vector manager initialized successfully.")
        except Exception as e:
            self.logger.error(
                f"Failed to initialize vector manager: {e}", exc_info=True
            )
