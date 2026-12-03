from collections.abc import Sequence

from src.domain.knowledge.nodes import NodeWithScore
from src.domain.knowledge.provenance import (
    default_provenance_tracker,
    generate_uuid7,
    is_valid_uuid7,
)
from src.domain.knowledge.source import Source
from src.features.rag.chat.shared.agent_runtime.events import ProgressReporter
from src.features.rag.knowledge.retrieval.ports import KnowledgeRetriever
from src.shared.models.messages import ChatMessage


def process_nodes(
    nodes: list[NodeWithScore],
    max_context_window: int,
    extract_all: bool = False,
) -> int:
    """Deduplicate retrieved nodes and count those retained in the context."""
    total_tokens = 0
    token_limit = max_context_window // 4
    seen_texts = set()
    processed_nodes = []
    for node in nodes:
        metadata = node.node.metadata
        if metadata.get("type") == "table":
            node.node.text = metadata.get("markdown_table", "")
            metadata["tokens"] = int(metadata.get("table_tokens", 0))
        node_tokens = int(metadata.get("tokens", 0))
        duplicate = node.node.text in seen_texts
        if not extract_all and processed_nodes and total_tokens + node_tokens > token_limit:
            # Ranked nodes arrive in best-first order: stop before the context
            # budget is exceeded instead of truncating chunks arbitrarily later.
            break
        if duplicate:
            if extract_all and (
                total_tokens <= token_limit or metadata.get("type") != "table"
            ):
                total_tokens += node_tokens
                processed_nodes.append(node)
        else:
            total_tokens += node_tokens
            seen_texts.add(node.node.text)
            processed_nodes.append(node)
    nodes[:] = processed_nodes
    return total_tokens


def normalize_nodes_to_sources(nodes: Sequence[NodeWithScore]) -> list[Source]:
    """Convert retrieved nodes into provenance-tracked source records."""
    sources = []
    for node in nodes:
        metadata = node.node.metadata or {}
        raw_id = metadata.get("knowledge_source_id")
        source_id = raw_id if is_valid_uuid7(raw_id) else generate_uuid7()
        default_provenance_tracker.advance_stage(
            source_id, "retrieved", neo4j_node_id=str(node.node.id_)
        )
        sources.append(
            Source(
                type=metadata.get("source_type", "docs"),
                knowledge_source_id=source_id,
                source_kind=metadata.get("source_kind", "doc"),
                filename=metadata.get("filename", "Unknown document"),
                text=str(node.node.text),
                chunk_number=metadata.get("chunk_number", 1),
                reference_index=metadata.get("index_in_doc"),
                s3_bucket=metadata.get("s3_bucket"),
                s3_path=metadata.get("s3_path"),
                s3_page=metadata.get("s3_page"),
                uri=metadata.get("og_uri"),
                id=str(node.node.id_),
            )
        )
    return sources


class DocSearchTool:
    def __init__(
        self, retriever: KnowledgeRetriever, max_context_window: int = 128_000
    ) -> None:
        """Configure document retrieval and its maximum source context size."""
        self.retriever = retriever
        self.max_context_window = max_context_window

    async def search(
        self,
        query: str,
        reporter: ProgressReporter,
        chat_history: list[ChatMessage] | None = None,
    ) -> list[Source]:
        """Retrieve authorized passages, normalize their sources, and report progress."""
        progress_id = reporter.start(
            "document_search", "Document search", "Searching authorized documents"
        )
        try:
            retrieval_query = query.strip()
            if not retrieval_query and chat_history:
                retrieval_query = "\n".join(
                    str(message.content or "") for message in chat_history
                ).strip()
            if not retrieval_query:
                raise ValueError(
                    "A query or chat history is required for document search."
                )
            self.retriever._similarity_top_k = 20
            nodes = self.retriever.retrieve(retrieval_query)
            process_nodes(nodes, self.max_context_window)
            nodes.sort(
                key=lambda node: (
                    node.node.metadata.get("filename", ""),
                    int(node.node.metadata.get("chunk_number", 0)),
                )
            )
            sources = normalize_nodes_to_sources(nodes)
            if sources:
                self.retriever.add_excluded_ids([source.id for source in sources])
            reporter.complete(
                progress_id,
                "document_search",
                "Document search",
                f"Retrieved {len(sources)} authorized passage(s)",
            )
            return sources
        except Exception:
            reporter.error(
                progress_id,
                "document_search",
                "Document search",
                "Document search failed",
            )
            raise
