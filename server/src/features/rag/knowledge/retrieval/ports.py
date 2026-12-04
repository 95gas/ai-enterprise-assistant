from typing import Protocol

from src.domain.knowledge.nodes import NodeWithScore, QueryBundle


class KnowledgeRetriever(Protocol):
    def retrieve(self, query_bundle: QueryBundle | str) -> list[NodeWithScore]:
        """Retrieve ranked knowledge nodes for a query."""
        ...

    def add_excluded_ids(self, excluded_ids: list[str]) -> None:
        """Exclude node IDs from subsequent retrievals."""
        ...
