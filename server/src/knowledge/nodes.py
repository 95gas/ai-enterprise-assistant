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
        return hashlib.sha256(self.text.encode("utf-8")).hexdigest()

    def get_content(self, metadata_mode: str = MetadataMode.NONE) -> str:
        if metadata_mode == MetadataMode.NONE or not self.metadata:
            return self.text
        metadata = "\n".join(f"{key}: {value}" for key, value in self.metadata.items())
        return f"{metadata}\n{self.text}" if metadata else self.text

    @classmethod
    def class_name(cls) -> str:
        return cls.__name__

    @classmethod
    def from_json(cls, value: str):
        data = json.loads(value)
        metadata = data.get("metadata", {})
        text = data.get("text", "")
        node_id = data.get("id_", str(uuid.uuid4()))
        return cls(text=text, metadata=metadata, id_=node_id)

    def set_content(self, text: str) -> None:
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
        return self.node.text


@dataclass
class QueryBundle:
    query_str: str
    embedding: Optional[list[float]] = None


class SimilarityPostprocessor:
    def __init__(self, similarity_cutoff: float = 0.0) -> None:
        self.similarity_cutoff = similarity_cutoff

    def postprocess_nodes(self, nodes, query_bundle=None):
        return [
            node for node in nodes
            if node.score is None or node.score >= self.similarity_cutoff
        ]
