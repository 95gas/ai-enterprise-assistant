from typing import Optional, Union
from abc import ABC, abstractmethod

from src.shared.connectors.neo4j.manager import Neo4jDBManager
from src.shared.logging.logger import DebugLogger


class KnowledgeRetrievalBase(ABC):
    """
    Base class for knowledge-retrieval implementations backed by the configured store.
    """

    def __init__(
        self,
        logger: Optional[DebugLogger] = None,
        db_manager: Optional[Neo4jDBManager] = None,
    ) -> None:
        """
        Initializes the retrieval implementation and its knowledge manager.

        :param db_manager: Instance of Neo4jDBManager for database interaction (optional).
        """
        self.logger = logger or DebugLogger(
            class_name=self.__class__.__name__, main_feature="SYSTEM"
        )
        self.db_manager = db_manager or Neo4jDBManager()
        self.knowledge_manager = None
        self._initialize_managers()

    def config_log(self, user: Optional[str]):
        """
        Sets the current user for the current logger and the class name to print.
        :param user: the user
        """
        self.logger.set_user(user)

    @abstractmethod
    def _initialize_managers(self) -> None:
        """
        Initializes the managers required by the retrieval implementation.
        Placeholder for future initialization logic.
        """
        pass
