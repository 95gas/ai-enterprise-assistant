from abc import ABC, abstractmethod
from typing import Optional

from src.shared.logging.logger import DebugLogger


class KnowledgeManager(ABC):
    """Base class for knowledge stores backed by Neo4j."""

    def __init__(self, store, logger: Optional[DebugLogger] = None) -> None:
        """Initialize the KnowledgeManager instance."""
        self.store = store
        self.logger = logger or DebugLogger(
            class_name=self.__class__.__name__,
            main_feature="SYSTEM",
        )

    def config_log(self, user: Optional[str]) -> None:
        """Set the logging context for knowledge operations."""
        self.logger.set_user(user)

    @abstractmethod
    def load_index(self) -> bool:
        """Check that the configured knowledge store is ready."""
