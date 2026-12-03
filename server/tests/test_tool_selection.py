"""Regression tests for reliable tool selection and bounded recovery."""

import asyncio
from types import SimpleNamespace

from config.settings import SettingsManager
from src.domain.knowledge.nodes import (
    NodeWithScore,
    RelativeScorePostprocessor,
    TextNode,
)
from src.features.evaluation.tool_selection import (
    load_tool_selection_dataset,
    score_actions,
    summarize_scores,
)
from src.features.rag.chat.agents.deps import OrchestratorDeps, OrchestratorInput
from src.features.rag.chat.agents.orchestrator import OrchestratorAgent
from src.features.rag.chat.agents.planner import IntentPlanner
from src.features.rag.chat.shared.agent_runtime.runtime import Context, StartEvent
from src.features.rag.chat.tools.code_sandbox import CodeSandboxTool
from src.features.rag.chat.tools.doc_search import process_nodes
from src.features.rag.knowledge.retrieval.retriever import CustomRetriever

settings = SettingsManager.get_instance().get_settings()


class _Reporter:
    def __init__(self):
        self.events = []

    def start(self, tool_name, label, message, *, detail=None):
        self.events.append((tool_name, "start", detail))
        return str(len(self.events))

    def complete(self, progress_id, tool_name, label, message, *, detail=None):
        self.events.append((tool_name, "complete", detail))

    def error(self, progress_id, tool_name, label, message, *, detail=None):
        self.events.append((tool_name, "error", detail))


class _Factory:
    llm = object()
    input_tokens = 0
    output_tokens = 0


def _task(action, sub_query="query"):
    return SimpleNamespace(action=action, sub_query=sub_query, reason="")


class _PlannerFactory:
    def __init__(self, task_lists):
        self.task_lists = list(task_lists)
        self.build_options = {}
        self.prompt = ""

    def build(self, config, **kwargs):
        self.build_options = kwargs
        return object()

    async def run_agent(self, _agent, prompt, **_kwargs):
        self.prompt = prompt
        tasks = self.task_lists.pop(0) if self.task_lists else []
        return SimpleNamespace(data=SimpleNamespace(tasks=tasks))


def test_golden_dataset_loads_and_is_scored():
    """The routing golden set is valid and scoring handles perfect/missed picks."""
    samples = load_tool_selection_dataset()
    assert len(samples) >= 20
    assert all(sample.id and sample.question for sample in samples)
    assert all(
        action
        in {"web_search", "document_search", "read_files", "write_markdown", "code"}
        for sample in samples
        for action in sample.expected_actions
    )
    assert score_actions(["document_search"], ["document_search"])["f1"] == 1.0
    assert score_actions(["document_search"], ["web_search"])["f1"] == 0.0
    summary = summarize_scores(
        [score_actions(["document_search"], ["document_search"])]
    )
    assert summary["accuracy"] == 1.0


def test_router_result_type_only_allows_available_actions():
    """PydanticAI structured output cannot select a specialist not in the schema."""
    factory = _PlannerFactory([[_task("document_search")]])
    deps = SimpleNamespace(doc_search=object(), web_search=None)
    request = OrchestratorInput(query="What is our refund policy?")
    asyncio.run(IntentPlanner(factory).plan(request.query, request, deps))

    result_type = factory.build_options["result_type"]
    task_type = result_type.model_fields["tasks"].annotation.__args__[0]
    action_annotation = task_type.model_fields["action"].annotation
    from typing import get_args

    assert set(get_args(action_annotation)) == {
        "document_search",
        "write_markdown",
        "code",
    }


def test_router_prompt_includes_visible_document_catalog():
    """A small catalog of authorized documents helps separate doc vs web routing."""
    factory = _PlannerFactory([[]])
    deps = SimpleNamespace(doc_search=object(), web_search=object())
    request = OrchestratorInput(
        query="Compare our policy with the market.",
        document_catalog=["refund_policy.pdf", "q3_report.md"],
    )
    asyncio.run(IntentPlanner(factory).plan(request.query, request, deps))
    assert "refund_policy.pdf, q3_report.md" in factory.prompt


def test_markdown_topic_does_not_trigger_file_creation():
    """Removing keyword heuristics stops false write_markdown selections."""
    factory = _PlannerFactory([[]])
    deps = SimpleNamespace(doc_search=object(), web_search=None)
    request = OrchestratorInput(
        query="What does our Markdown style guide say about headings?"
    )
    plan = asyncio.run(IntentPlanner(factory).plan(request.query, request, deps))
    assert plan.actions == []


def test_small_talk_skips_the_routing_model():
    """Greetings bypass the planner and still reach answer synthesis."""

    class Planner:
        async def plan(self, *_args, **_kwargs):
            raise AssertionError("planner must not run for greetings")

        @staticmethod
        def is_small_talk(query, request):
            return IntentPlanner.is_small_talk(query, request)

        def available_actions(self, query, request, deps):
            return ["write_markdown", "code"]

    deps = OrchestratorDeps(
        agent_factory=_Factory(),
        web_search=None,
        doc_search=None,
        code_sandbox=CodeSandboxTool(),
        vision_runner=None,
        reporter=_Reporter(),
        user=None,
        session_id=None,
    )
    agent = OrchestratorAgent(deps, OrchestratorInput(query="Hello!"))
    agent.planner = Planner()

    async def synthesize(_context, _query, _history, _summaries, _sources):
        """Return a canned greeting answer."""
        return "Hello! How can I help?"

    agent.synthesizer.synthesize = synthesize
    result = asyncio.run(agent.run_agent(Context(asyncio.Queue()), StartEvent()))
    assert result.response == "Hello! How can I help?"


def test_bounded_retry_runs_once_when_search_finds_nothing():
    """A single reformulated retry recovers from an empty first search."""
    from src.domain.knowledge.source import Source

    calls = []

    class Search:
        async def search(self, query, reporter):
            calls.append(query)
            if len(calls) == 1:
                return []
            return [Source(type="docs", filename="policy.md", text="Refund is 30 days.", id="src-1")]

    deps = OrchestratorDeps(
        agent_factory=_Factory(),
        web_search=None,
        doc_search=Search(),
        code_sandbox=CodeSandboxTool(),
        vision_runner=None,
        reporter=_Reporter(),
        user=None,
        session_id=None,
    )
    agent = OrchestratorAgent(
        deps, OrchestratorInput(query="What is the refund policy?")
    )

    async def plan(*_args):
        """Select document search only."""
        return SimpleNamespace(
            tasks=[_task("document_search", "refund policy")], actions=[]
        )

    async def synthesize(_context, _query, _history, summaries, sources):
        """Verify recovered evidence reaches synthesis."""
        assert len(summaries) == 1
        assert sources
        return "Refund is 30 days. [1]"

    agent.planner.plan = plan
    agent.synthesizer.synthesize = synthesize
    result = asyncio.run(agent.run_agent(Context(asyncio.Queue()), StartEvent()))
    assert result.response == "Refund is 30 days. [1]"
    assert len(calls) == 2


def test_small_evidence_skips_intermediate_summarization(monkeypatch):
    """Small result sets go straight to synthesis without an extra LLM call."""
    from src.domain.knowledge.source import Source

    def unexpected(*_args, **_kwargs):
        raise AssertionError("summarize_sources must not run for small evidence")

    monkeypatch.setattr(
        "src.features.rag.chat.agents.orchestrator.summarize_sources", unexpected
    )

    class Search:
        async def search(self, query, reporter):
            return [Source(type="docs", filename="a.md", text="short", id="a")]

    deps = OrchestratorDeps(
        agent_factory=_Factory(),
        web_search=None,
        doc_search=Search(),
        code_sandbox=CodeSandboxTool(),
        vision_runner=None,
        reporter=_Reporter(),
        user=None,
        session_id=None,
    )
    agent = OrchestratorAgent(deps, OrchestratorInput(query="Tell me about a.md"))

    async def plan(*_args):
        """Select document search only."""
        return SimpleNamespace(tasks=[_task("document_search")], actions=[])

    async def synthesize(_context, _query, _history, summaries, _sources):
        """Confirm the deterministic evidence summary exists."""
        assert "[1] a.md: short" in summaries[0][1]
        return "Answer [1]"

    agent.planner.plan = plan
    agent.synthesizer.synthesize = synthesize
    result = asyncio.run(agent.run_agent(Context(asyncio.Queue()), StartEvent()))
    assert result.response == "Answer [1]"


def test_hybrid_query_uses_rrf_instead_of_score_normalization():
    """Fused ranking no longer forces the top chunk of every query to 1.0."""
    query = CustomRetriever._get_search_index_query(True)
    assert "1.0 / (60.0 + rank + 1)" in query
    assert "sum(score) AS score" in query
    assert "score / max" not in query


def test_relative_score_postprocessor_uses_best_hit_ratio():
    """Relative filtering keeps strong candidates without an absolute cutoff."""
    nodes = [
        NodeWithScore(node=TextNode(text="one"), score=0.02),
        NodeWithScore(node=TextNode(text="two"), score=0.01),
        NodeWithScore(node=TextNode(text="three"), score=0.005),
    ]
    kept = RelativeScorePostprocessor(min_ratio=0.5).postprocess_nodes(nodes)
    assert [node.text for node in kept] == ["one", "two"]


def test_process_nodes_enforces_token_budget():
    """Document retrieval stops before exceeding the computed token budget."""
    nodes = [
        NodeWithScore(
            node=TextNode(text=f"chunk-{index}", metadata={"tokens": 5}),
            score=1.0 - index / 10,
        )
        for index in range(10)
    ]
    total = process_nodes(nodes, max_context_window=40)
    assert len(nodes) < 10
    assert total <= 10


def test_internal_knowledge_defaults_match_existing_clients():
    """Both request models enable authorized document search by default."""
    from src.api.conversation import ChatInteractionRequest
    from src.features.rag.chat.api.schemas import ChatInvokeRequest

    assert ChatInvokeRequest(invoke="chat", user_question="hi").internal_knowledge
    assert ChatInteractionRequest(
        invoke="chat", selected_language="en", user_question="hi"
    ).internal_knowledge
