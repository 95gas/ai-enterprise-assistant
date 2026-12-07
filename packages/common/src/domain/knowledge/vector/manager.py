from typing import Sequence

from src.shared.logging.logger import DebugLogger
from src.domain.knowledge.base import KnowledgeManager
from src.domain.knowledge.nodes import BaseNode


class VectorManager(KnowledgeManager):
    """Stores embedded document chunks in Neo4j."""

    def __init__(self, store, logger: DebugLogger = None) -> None:
        """Initialize the VectorManager instance."""
        super().__init__(store, logger)
        self.logger.info("Vector index backend initialized.")

    def load_index(self) -> bool:
        """Load index."""
        self.logger.info("Neo4j vector store is ready.")
        return True

    def insert_nodes(self, nodes: Sequence[BaseNode], filename: str) -> None:
        """Insert nodes into the vector store."""
        if not nodes:
            return
        rows = [
            {
                "id": node.id_,
                "text": node.text,
                "embedding": node.embedding,
                "metadata": node.metadata,
            }
            for node in nodes
        ]
        self.logger.info(f"Storing document {filename} in the knowledge base")
        query = """
        UNWIND $rows AS row
        MERGE (node:Chunk {id: row.id})
        SET node += row.metadata,
            node.text = row.text,
            node.embedding = row.embedding
        """
        self.store.query_graph_db(query, {"rows": rows})
        self.logger.success(
            f"Stored document {filename} in the knowledge base successfully."
        )
