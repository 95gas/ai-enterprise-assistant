import hashlib
import json
import uuid
from dataclasses import dataclass, field
from typing import Any, Optional


class MetadataMode:
    NONE = "none"
    LLM = "llm"
    EMBED = "embed"


@dataclass
class BaseNode:
    text: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)
    embedding: Optional[list[float]] = None
    id_: str = field(default_factory=lambda: str(uuid.uuid4()))

    @property
    def hash(self) -> str:
        """Return a stable hash for the node."""
        return hashlib.sha256(self.text.encode("utf-8")).hexdigest()

    def get_content(self, metadata_mode: str = MetadataMode.NONE) -> str:
        """Return content."""
        if metadata_mode == MetadataMode.NONE or not self.metadata:
            return self.text
        metadata = "\n".join(f"{key}: {value}" for key, value in self.metadata.items())
        return f"{metadata}\n{self.text}" if metadata else self.text

    @classmethod
    def class_name(cls) -> str:
        """Return the node class name."""
        return cls.__name__

    @classmethod
    def from_json(cls, value: str):
        """Create a node from its JSON representation."""
        data = json.loads(value)
        metadata = data.get("metadata", {})
        text = data.get("text", "")
        node_id = data.get("id_", str(uuid.uuid4()))
        return cls(text=text, metadata=metadata, id_=node_id)

    def set_content(self, text: str) -> None:
        """Set content."""
        self.text = text


class TextNode(BaseNode):
    def __init__(
        self,
        text: str = "",
        metadata: Optional[dict[str, Any]] = None,
        embedding: Optional[list[float]] = None,
        id_: Optional[str] = None,
        **_: Any,
    ) -> None:
        """Initialize the TextNode instance."""
        super().__init__(
            text=text,
            metadata=metadata or {},
            embedding=embedding,
            id_=id_ or str(uuid.uuid4()),
        )


class ImageNode(TextNode):
    pass


class IndexNode(TextNode):
    pass


@dataclass
class NodeWithScore:
    node: BaseNode
    score: Optional[float] = None

    @property
    def text(self) -> str:
        """Return the node text."""
        return self.node.text


@dataclass
class QueryBundle:
    query_str: str
    embedding: Optional[list[float]] = None


class SimilarityPostprocessor:
    def __init__(self, similarity_cutoff: float = 0.0) -> None:
        """Initialize the SimilarityPostprocessor instance."""
        self.similarity_cutoff = similarity_cutoff

    def postprocess_nodes(self, nodes, query_bundle=None):
        """Normalize and enrich the processed nodes."""
        return [
            node
            for node in nodes
            if node.score is None or node.score >= self.similarity_cutoff
        ]


class RelativeScorePostprocessor:
    """Keep the strongest candidates relative to the best hit of this query."""

    def __init__(self, min_ratio: float = 0.5, max_nodes: int = 20) -> None:
        """Configure the minimum score ratio and maximum number of nodes."""
        self.min_ratio = min_ratio
        self.max_nodes = max_nodes

    def postprocess_nodes(self, nodes, query_bundle=None):
        """Filter fused/reranked scores without assuming an absolute scale."""
        del query_bundle
        scored = [node for node in nodes if node.score is not None]
        if not scored:
            return list(nodes)[: self.max_nodes]
        top_score = max(float(node.score) for node in scored)
        threshold = top_score * self.min_ratio
        kept = [
            node
            for node in nodes
            if node.score is None or float(node.score) >= threshold
        ]
        return kept[: self.max_nodes]
