from src.common.logging.logger import DebugLogger
from src.knowledge.base import KnowledgeManager


class GraphManager(KnowledgeManager):
    """Manages the Neo4j connection used by the knowledge graph."""

    def __init__(self, store, logger: DebugLogger = None) -> None:
        super().__init__(store, logger)
        self.logger.info("Graph storage backend initialized.")

    def load_index(self) -> bool:
        self.logger.info("Neo4j graph store is ready.")
        return True
