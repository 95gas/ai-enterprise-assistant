from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from config.settings import LLMConfig
from src.domain.knowledge.source import Source
from src.features.rag.chat.shared.agent_runtime.events import ProgressReporter
from src.features.rag.chat.shared.agent_runtime.llm_factory import AgentFactory
from src.features.rag.chat.tools.attachments import ChatAttachment
from src.features.rag.chat.tools.doc_search import DocSearchTool
from src.features.rag.chat.tools.web_search import WebSearchTool
from src.shared.models.messages import ChatMessage


@dataclass
class ExecutionState:
    sources: list[Source] = field(default_factory=list)
    workspace_files: dict[str, str] = field(default_factory=dict)
    generated_files: dict[str, str] = field(default_factory=dict)

    def add_sources(self, new_sources: list[Source]) -> None:
        """Add unseen sources and assign each a sequential citation reference."""
        existing_ids = {source.id for source in self.sources}
        for source in new_sources:
            if source.id in existing_ids:
                continue
            source.reference_id = len(self.sources) + 1
            self.sources.append(source)
            existing_ids.add(source.id)


@dataclass
class OrchestratorInput:
    query: str
    history: list[ChatMessage] = field(default_factory=list)
    attachments: list[ChatAttachment] = field(default_factory=list)
    workspace_files: dict[str, str] = field(default_factory=dict)
    provided_sources: list[Source] = field(default_factory=list)
    document_catalog: list[str] = field(default_factory=list)
    generate_title: bool = False
    title_source: str | None = None
    approval_id: str | None = None


@dataclass
class OrchestratorDeps:
    agent_factory: AgentFactory
    web_search: WebSearchTool | None
    doc_search: DocSearchTool | None
    vision_runner: Callable[..., Any] | None
    reporter: ProgressReporter
    user: str | None
    session_id: str | None
    code_agent_web_search_enabled: bool = True
    workspace_mcp: Any | None = None
    workspace_tools: list[dict[str, Any]] = field(default_factory=list)
    filesystem: Any | None = None
    filesystem_tools: list[dict[str, Any]] = field(default_factory=list)
    synthesis_config: LLMConfig | None = None
