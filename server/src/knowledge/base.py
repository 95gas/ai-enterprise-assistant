from abc import ABC, abstractmethod
from typing import Optional

from src.common.logging.logger import DebugLogger


class KnowledgeManager(ABC):
    """Base class for knowledge stores backed by Neo4j."""

    def __init__(self, store, logger: Optional[DebugLogger] = None) -> None:
        self.store = store
        self.logger = logger or DebugLogger(
            class_name=self.__class__.__name__,
            main_feature="SYSTEM",
        )

    def config_log(self, user: Optional[str]) -> None:
        self.logger.set_user(user)

    @abstractmethod
    def load_index(self) -> bool:
        """Check that the configured knowledge store is ready."""
