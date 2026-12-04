import asyncio
import base64
import io
import json
import logging
from types import SimpleNamespace

import openpyxl
import pytest
from pydantic_ai.messages import ModelRequest
from pydantic_ai.models.test import TestModel

from config.settings import SettingsManager
from src.domain.knowledge.nodes import NodeWithScore, TextNode
from src.domain.knowledge.source import Source
from src.features.rag.chat.agents.deps import (
    ExecutionState,
    OrchestratorDeps,
    OrchestratorInput,
)
from src.features.rag.chat.agents.orchestrator import OrchestratorAgent
from src.features.rag.chat.agents.planner import IntentPlan, IntentPlanner, SubTask
from src.features.rag.chat.agents.specialists import (
    MarkdownDocument,
    generate_markdown_doc,
)
from src.features.rag.chat.agents.synthesizer import fallback_answer
from src.features.rag.chat.shared.agent_runtime.llm_factory import AgentFactory
from src.features.rag.chat.shared.agent_runtime.runtime import Context, StartEvent
from src.features.rag.chat.shared.hitl.gate import HITLApprovalRequired, HITLGate
from src.features.rag.chat.tools import attachments, code_sandbox
from src.features.rag.chat.tools.code_sandbox import CodeSandboxTool, validate_workspace
from src.features.rag.chat.tools.doc_search import DocSearchTool
from src.features.rag.chat.tools.web_search import WebSearchTool
from src.shared.models.messages import ChatMessage, MessageRole
from src.shared.models.pydantic_ai_adapter import (
    OpenRouterPydanticAIModel,
    build_pydantic_ai_model,
    to_pydantic_ai_messages,
)


class FakeReporter:
    def __init__(self):
        """Create a progress reporter that records emitted events."""
        self.events = []

    def start(self, tool_name, label, message, *, detail=None):
        """Record a start event and return its generated ID."""
        progress_id = f"progress-{len(self.events)}"
        self.events.append(("start", progress_id, tool_name, label, message, detail))
        return progress_id

    def complete(self, progress_id, tool_name, label, message, *, detail=None):
        """Record a completed progress event."""
        self.events.append(("complete", progress_id, tool_name, label, message, detail))

    def error(self, progress_id, tool_name, label, message, *, detail=None):
        """Record a failed progress event."""
        self.events.append(("error", progress_id, tool_name, label, message, detail))


def test_empty_fallback_logs_why_it_was_used(caplog):
    with caplog.at_level(
        logging.WARNING,
        logger="ask.telemetry",
    ):
        answer = fallback_answer([], [])

    assert (
        answer == "I couldn't generate a complete answer this time. Please try again."
    )
    assert "no usable specialist summaries or source excerpts were available" in (
        caplog.text
    )


def test_pydantic_ai_adapter_preserves_model_and_converts_messages():
    """Keep existing models and convert role/content messages to Pydantic AI."""
    model = TestModel()
    assert build_pydantic_ai_model(model) is model
    messages = to_pydantic_ai_messages(
        [
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": "hello"},
        ]
    )
    assert len(messages) == 2
    assert isinstance(messages[0], ModelRequest)


def test_pydantic_ai_adapter_strips_provider_prefix_from_model_name():
    """Remove the provider prefix before creating an OpenRouter model."""
    model = build_pydantic_ai_model(
        provider="openrouter",
        model_name="openrouter:openai/gpt-6-luna",
    )
    assert isinstance(model, OpenRouterPydanticAIModel)
    assert model.model_name == "openai/gpt-6-luna"


def test_agent_factory_records_every_non_stream_and_stream_call():
    """Record token usage for both complete and streamed agent runs."""
    settings = SettingsManager.get_instance().get_settings()
    recorded = []

    class Usage:
        input_tokens = 7
        output_tokens = 3

    class Result:
        data = "answer"

        def usage(self):
            """Return fixed token usage for the fake agent result."""
            return Usage()

        async def stream_text(self):
            """Yield two chunks to exercise streaming token accounting."""
            yield "The answer"
            yield "The answer is 42."

    class StreamContext:
        async def __aenter__(self):
            """Expose the fake result from the async stream context."""
            return Result()

        async def __aexit__(self, *_args):
            """Leave exception handling to the surrounding test."""
            return False

    class FakeAgent:
        def __init__(self, **kwargs):
            """Store the configured model used by the fake factory."""
            self.model = kwargs["model"]

        async def run(self, *_args, **_kwargs):
            """Return a completed fake agent result."""
            return Result()

        def run_stream(self, *_args, **_kwargs):
            """Return a context manager for the fake streamed result."""
            return StreamContext()

    factory = AgentFactory(
        llm=object(),
        provider="openai",
        token_recorder=lambda *args: recorded.append(args),
        agent_class=FakeAgent,
        model_builder=lambda *_args, **_kwargs: "configured-model",
    )
    agent = factory.build(settings.llm_synthesis, name="Test")
    asyncio.run(factory.run_agent(agent, "prompt", label="Planner"))
    chunks = asyncio.run(
        _collect(factory.run_stream(agent, "prompt", label="Synthesizer"))
    )

    assert chunks == ["The answer", "The answer is 42."]
    assert [entry[0:2] for entry in recorded] == [(7, 3), (7, 3)]
    assert [entry[3] for entry in recorded] == ["Planner", "Synthesizer"]
    assert (factory.input_tokens, factory.output_tokens) == (14, 6)


def test_agent_factory_supports_legacy_usage_field_names():
    """Record token counts exposed by older PydanticAI usage objects."""
    settings = SettingsManager.get_instance().get_settings()
    recorded = []

    class Usage:
        request_tokens = 11
        response_tokens = 5

    class Result:
        data = "answer"

        def usage(self):
            return Usage()

    class FakeAgent:
        def __init__(self, **kwargs):
            self.model = kwargs["model"]

        async def run(self, *_args, **_kwargs):
            return Result()

    factory = AgentFactory(
        llm=object(),
        provider="openai",
        token_recorder=lambda *args: recorded.append(args),
        agent_class=FakeAgent,
        model_builder=lambda *_args, **_kwargs: "configured-model",
    )
    agent = factory.build(settings.llm_synthesis, name="Test")

    asyncio.run(factory.run_agent(agent, "prompt", label="Planner"))

    assert recorded[0][0:2] == (11, 5)
    assert (factory.input_tokens, factory.output_tokens) == (11, 5)


async def _collect(iterator):
    """Collect all yielded chunks from an asynchronous iterator."""
    return [chunk async for chunk in iterator]


def test_intent_planner_filters_unavailable_tools_without_keyword_forcing():
    """Drop unavailable planner actions rather than inferring them from keywords."""
    planned = SimpleNamespace(
        tasks=[
            SimpleNamespace(action="web_search", sub_query="Acme", reason=""),
            SimpleNamespace(action="document_search", sub_query="Acme", reason=""),
        ]
    )

    class FakeAgentFactory:
        def build(self, *_args, **_kwargs):
            """Return a placeholder agent for planner construction."""
            return object()

        async def run_agent(self, *_args, **_kwargs):
            """Return the predetermined planner result."""
            return SimpleNamespace(data=planned)

    request = OrchestratorInput(query="Who is Acme and what is it?")
    deps = SimpleNamespace(web_search=None, doc_search=None)
    result = asyncio.run(
        IntentPlanner(FakeAgentFactory()).plan(request.query, request, deps)
    )

    assert result.actions == []
    assert result.tasks == []


def test_intent_planner_advertises_only_available_tools_and_passes_history():
    """Describe only permitted specialists and use native PydanticAI history."""
    captured = {}

    class FakeAgentFactory:
        def build(self, config, **kwargs):
            captured["build"] = kwargs
            return object()

        async def run_agent(self, _agent, prompt, **kwargs):
            captured["prompt"] = prompt
            captured["kwargs"] = kwargs
            return SimpleNamespace(
                data=SimpleNamespace(
                    tasks=[
                        SimpleNamespace(
                            action="document_search",
                            sub_query="Acme refund policy",
                            reason="Internal policy.",
                        )
                    ]
                )
            )

    request = OrchestratorInput(
        query="What does it say?",
        history=[
            ChatMessage(role=MessageRole.USER, content="Tell me about Acme."),
            ChatMessage(role=MessageRole.ASSISTANT, content="Sure, what specifically?"),
        ],
    )
    deps = SimpleNamespace(web_search=None, doc_search=object())
    result = asyncio.run(
        IntentPlanner(FakeAgentFactory()).plan(request.query, request, deps)
    )

    assert "document_search, write_markdown, code" in captured["build"]["system_prompt"]
    assert "web_search" not in captured["build"]["system_prompt"]
    assert "Reference date:" in captured["prompt"]
    assert captured["kwargs"]["message_history"] is not None
    assert result.actions == ["document_search"]
    assert len(result.tasks) == 1
    assert result.tasks[0].action == "document_search"
    assert result.tasks[0].sub_query == "Acme refund policy"


def test_intent_planner_keeps_model_sub_query_without_entity_heuristics():
    """Trust the model's self-contained sub-query instead of appending entities."""

    class FakeAgentFactory:
        def build(self, *_args, **_kwargs):
            return object()

        async def run_agent(self, *_args, **_kwargs):
            return SimpleNamespace(
                data=SimpleNamespace(
                    tasks=[
                        SimpleNamespace(
                            action="document_search",
                            sub_query="remote work stipend",
                            reason="Policy question.",
                        )
                    ]
                )
            )

    request = OrchestratorInput(
        query="What is the amount?",
        history=[
            ChatMessage(
                role=MessageRole.USER,
                content="How does the policy work at Acme?",
            )
        ],
    )
    deps = SimpleNamespace(web_search=None, doc_search=object())
    result = asyncio.run(
        IntentPlanner(FakeAgentFactory()).plan(request.query, request, deps)
    )

    assert result.actions == ["document_search"]
    assert len(result.tasks) == 1
    assert result.tasks[0].sub_query == "remote work stipend"


def test_pydantic_ai_adapter_respects_different_model_name_override():
    """Allow specialist configs to override the base model name while preserving TestModel."""
    base = build_pydantic_ai_model(
        provider="openrouter",
        model_name="openrouter:openai/gpt-6-luna",
    )
    same = build_pydantic_ai_model(
        base,
        provider="openrouter",
        model_name="openrouter:openai/gpt-6-luna",
    )
    override = build_pydantic_ai_model(
        base,
        provider="openrouter",
        model_name="openrouter:google/gemini-2.5-flash",
    )
    test_model = TestModel()
    preserved_test = build_pydantic_ai_model(
        test_model,
        provider="openrouter",
        model_name="openrouter:openai/gpt-6-luna",
    )

    assert same is base
    assert override is not base
    assert override.model_name == "google/gemini-2.5-flash"
    assert preserved_test is test_model


def test_execution_state_deduplicates_sources_and_assigns_sequential_references():
    """Deduplicate source IDs while assigning sequential citation references."""
    state = ExecutionState()
    first = Source(type="web", filename="One", id="source-1")
    duplicate = Source(type="web", filename="Duplicate", id="source-1")
    second = Source(type="docs", filename="Two", id="source-2")

    state.add_sources([first, duplicate, second])

    assert state.sources == [first, second]
    assert [source.reference_id for source in state.sources] == [1, 2]


def test_doc_search_processes_results_and_excludes_retrieved_ids():
    """Normalize search results and exclude retrieved source IDs from later calls."""
    nodes = [
        NodeWithScore(
            TextNode(
                text="same passage",
                metadata={"filename": "guide.md", "chunk_number": 2},
            ),
            score=0.9,
        ),
        NodeWithScore(
            TextNode(
                text="same passage",
                metadata={"filename": "guide.md", "chunk_number": 1},
            ),
            score=0.8,
        ),
    ]

    class FakeRetriever:
        def __init__(self):
            """Initialize a fake retriever with an empty exclusion list."""
            self.excluded = []

        def retrieve(self, _query):
            """Return a fresh copy of the test nodes."""
            return nodes.copy()

        def add_excluded_ids(self, values):
            """Record source IDs excluded after retrieval."""
            self.excluded.extend(values)

    retriever = FakeRetriever()
    reporter = FakeReporter()
    sources = asyncio.run(DocSearchTool(retriever).search("guide", reporter))

    assert len(sources) == 1
    assert sources[0].reference_id is None
    assert retriever.excluded == [sources[0].id]
    assert reporter.events[-1][0] == "complete"


def test_web_search_returns_deduplicated_bounded_sources(monkeypatch):
    """Deduplicate search URLs and stop at the configured result limit."""

    class FakeResponse:
        def raise_for_status(self):
            """Represent a successful HTTP response."""
            pass

        def json(self):
            """Return search results with a duplicate URL."""
            return {
                "results": [
                    {"url": "https://example.test/a", "title": "A", "content": "text"},
                    {"url": "https://example.test/a", "title": "Duplicate"},
                    {"url": "https://example.test/b", "title": "B"},
                ]
            }

    class FakeClient:
        def __init__(self, **_kwargs):
            """Create the asynchronous HTTP client stub."""
            pass

        async def __aenter__(self):
            """Enter the fake asynchronous client context."""
            return self

        async def __aexit__(self, *_args):
            """Exit the fake asynchronous client context."""
            return False

        async def get(self, *_args, **_kwargs):
            """Return the fixture response for any search request."""
            return FakeResponse()

    monkeypatch.setattr(
        "src.features.rag.chat.tools.web_search.httpx.AsyncClient", FakeClient
    )
    sources = asyncio.run(
        WebSearchTool(searxng_url="https://search.test", top_pages=2).search(
            "query", FakeReporter()
        )
    )

    assert [source.filename for source in sources] == ["A", "B"]
    assert len({source.id for source in sources}) == 2


def test_code_sandbox_requires_and_consumes_matching_approval():
    """Require approval once and consume it only for the matching code request."""
    gate = HITLGate(auto_approve=False)
    calls = []

    async def fake_run_code(**kwargs):
        """Capture the sandbox request and return a successful result."""
        calls.append(kwargs)
        return "Sandbox run passed."

    tool = CodeSandboxTool(hitl_gate=gate, run_code_fn=fake_run_code)
    reporter = FakeReporter()
    workspace = {}
    approval_ids = []

    async def execute(approval_id=None):
        """Run the same code request with an optional approval ID."""
        return await tool.execute(
            "python",
            "print('safe')",
            workspace,
            run_tests=False,
            user="alice",
            session_id="chat-1",
            approval_id=approval_id,
            reporter=reporter,
        )

    async def scenario():
        """Obtain approval, approve it, and retry the matching execution."""
        with pytest.raises(HITLApprovalRequired) as required:
            await execute()
        approval_ids.append(required.value.approval_id)
        gate.approve(required.value.approval_id)
        return await execute(required.value.approval_id)

    assert asyncio.run(scenario()) == "Sandbox run passed."
    assert len(calls) == 1
    assert calls[0]["files"] == {"main.py": "print('safe')"}
    assert gate.get_request(approval_ids[0]).status == "consumed"


def test_workspace_validation_rejects_traversal_and_bounds_code():
    """Enforce workspace path, language, file-count, and size constraints."""
    assert validate_workspace("python", "print('ok')") == {"main.py": "print('ok')"}
    with pytest.raises(ValueError, match="Invalid workspace path"):
        validate_workspace("python", "", {"../outside.py": "print(1)"})
    with pytest.raises(ValueError, match="Unsupported language"):
        validate_workspace("bash", "echo unsafe")
    with pytest.raises(ValueError, match="size limit"):
        validate_workspace("python", "x" * (code_sandbox.MAX_FILE_BYTES + 1))
    with pytest.raises(ValueError, match="at most 2 files"):
        code_sandbox.validate_workspace_files(
            {"one.py": "", "two.py": "", "three.py": ""}
        )


def test_attachment_decoding_and_extraction_preserve_text_and_workbooks():
    """Decode CSV and workbook uploads into readable extracted text."""
    csv_payload = {
        "filename": "scores.csv",
        "content_base64": base64.b64encode(b"name,score\nAda,10").decode(),
    }
    csv_attachment = attachments.decode_chat_attachments([csv_payload])[0]
    csv_result = attachments.extract_chat_attachment(csv_attachment)
    assert all(
        value in csv_result.text for value in ("name", "score", "Ada", "10")
    )

    workbook = openpyxl.Workbook()
    workbook.active.title = "Scores"
    workbook.active.append(["name", "score"])
    workbook.active.append(["Ada", 10])
    stream = io.BytesIO()
    workbook.save(stream)
    xlsx_attachment = attachments.decode_chat_attachments(
        [
            {
                "filename": "scores.xlsx",
                "content_base64": base64.b64encode(stream.getvalue()).decode(),
            }
        ]
    )[0]
    workbook_text = attachments.extract_chat_attachment(xlsx_attachment).text
    assert all(
        value in workbook_text
        for value in ("Scores", "name", "score", "Ada", "10")
    )

    code_attachment = attachments.decode_chat_attachments(
        [
            {
                "filename": "analysis.py",
                "content_base64": base64.b64encode(b"print('hello')").decode(),
            }
        ]
    )[0]
    assert "print('hello')" in attachments.extract_chat_attachment(code_attachment).text


def test_attachment_history_summary_is_bounded():
    """Keep attachment content previews small enough for persisted chat JSON."""
    from features.rag.chat.core.service import ChatService

    attachment = attachments.decode_chat_attachments(
        [
            {
                "filename": "notes.txt",
                "content_base64": base64.b64encode(b"x" * 8_000).decode(),
            }
        ]
    )[0]

    summary = ChatService._attachment_summary(attachment)
    assert len(summary) == 6_001
    assert summary.endswith("…")


def test_attachment_decoder_rejects_invalid_file_payloads():
    """Reject unsupported extensions and malformed base64 uploads."""
    with pytest.raises(ValueError, match="Unsupported uploaded file type"):
        attachments.decode_chat_attachments(
            [{"filename": "payload.exe", "content_base64": "eA=="}]
        )
    with pytest.raises(ValueError, match="not valid base64"):
        attachments.decode_chat_attachments(
            [{"filename": "notes.md", "content_base64": "%%%"}]
        )


def test_attachment_library_extracts_uploaded_images():
    """Keep raster uploads available to the existing vision specialist."""
    from PIL import Image

    image_buffer = io.BytesIO()
    Image.new("RGB", (4, 4), color="red").save(image_buffer, format="PNG")
    attachment = attachments.decode_chat_attachments(
        [
            {
                "filename": "chart.png",
                "content_base64": base64.b64encode(image_buffer.getvalue()).decode(),
            }
        ]
    )[0]

    extracted = attachments.extract_chat_attachment(attachment)
    assert extracted.image is not None
    assert extracted.image.size == (4, 4)


def test_attachment_library_enforces_pdf_page_limit(monkeypatch):
    """Reject PDFs over the configured page cap after bounded processing."""
    import fitz

    document = fitz.open()
    document.new_page().insert_text((72, 72), "First page")
    document.new_page().insert_text((72, 72), "Second page")
    monkeypatch.setattr(attachments.settings, "CHAT_ATTACHMENT_MAX_PDF_PAGES", 1)
    attachment = attachments.decode_chat_attachments(
        [
            {
                "filename": "two-pages.pdf",
                "content_base64": base64.b64encode(document.tobytes()).decode(),
            }
        ]
    )[0]

    with pytest.raises(ValueError, match="1-page limit"):
        attachments.extract_chat_attachment(attachment)


def test_run_code_waits_for_runner_result_and_cleans_job_files(tmp_path, monkeypatch):
    """Wait for a sandbox result and remove request and result files afterward."""
    monkeypatch.setenv("CODE_SANDBOX_JOBS_DIR", str(tmp_path))

    async def fake_sleep(_):
        """Create a successful result when the runner is polled."""
        requests = list((tmp_path / "requests").glob("*.json"))
        assert len(requests) == 1
        job = json.loads(requests[0].read_text(encoding="utf-8"))
        result_path = tmp_path / "results" / f"{job['job_id']}.json"
        result_path.write_text(
            json.dumps(
                {
                    "exit_code": 0,
                    "timed_out": False,
                    "command": "python main.py",
                    "output": "ok",
                }
            ),
            encoding="utf-8",
        )

    monkeypatch.setattr(code_sandbox.asyncio, "sleep", fake_sleep)
    result = asyncio.run(code_sandbox.run_code(language="python", code="print('ok')"))

    assert "passed" in result
    assert "ok" in result
    assert not list((tmp_path / "requests").glob("*.json"))
    assert not list((tmp_path / "results").glob("*.json"))


def test_markdown_generation_is_validated_and_kept_in_memory():
    """Validate generated Markdown and keep the result in execution state."""

    class FakeFactory:
        def build(self, *_args, **_kwargs):
            """Return a placeholder Markdown agent."""
            return object()

        async def run_agent(self, *_args, **_kwargs):
            """Return a valid Markdown document fixture."""
            return SimpleNamespace(
                data=MarkdownDocument(filename="summary.md", content="# Summary")
            )

    state = ExecutionState()
    reporter = FakeReporter()
    answer = asyncio.run(
        generate_markdown_doc(
            FakeFactory(), "write a summary", [], [], [], state, reporter
        )
    )

    assert answer == "Created Markdown file summary.md."
    assert state.generated_files == {"summary.md": "# Summary"}


def test_chat_service_is_the_file_persistence_boundary(tmp_path, monkeypatch):
    """Persist generated chat files under the configured chat storage directory."""
    from features.rag.chat.core import service

    monkeypatch.setattr(service, "settings", SimpleNamespace(STORAGE_CHATS=tmp_path))
    service.ChatService._persist_generated_files("chat-1", {"summary.md": "# Summary"})

    assert (tmp_path / "chat-1" / "summary.md").read_text(encoding="utf-8") == (
        "# Summary"
    )


def test_orchestrator_runs_independent_searches_concurrently(monkeypatch):
    """Run web and document searches concurrently before answer synthesis."""
    started = set()
    both_started = asyncio.Event()

    class SearchTool:
        def __init__(self, name):
            """Configure a search stub whose name identifies its result."""
            self.name = name

        async def search(self, _query, _reporter):
            """Wait until both search stubs have started, then return a source."""
            started.add(self.name)
            if len(started) == 2:
                both_started.set()
            await asyncio.wait_for(both_started.wait(), timeout=1)
            return [Source(type="web", filename=self.name, id=self.name)]

    class FakeFactory:
        llm = object()
        input_tokens = 1
        output_tokens = 1

    reporter = FakeReporter()
    deps = OrchestratorDeps(
        agent_factory=FakeFactory(),
        web_search=SearchTool("web"),
        doc_search=SearchTool("docs"),
        code_sandbox=CodeSandboxTool(),
        vision_runner=None,
        reporter=reporter,
        user=None,
        session_id=None,
    )
    request = OrchestratorInput(query="Find this")
    agent = OrchestratorAgent(deps, request)

    async def plan(*_args):
        """Request independent web and document searches."""
        return IntentPlan(
            tasks=[
                SubTask(action="web_search", sub_query="Find this on the web"),
                SubTask(action="document_search", sub_query="Find this in documents"),
            ]
        )

    async def summarize(_factory, name, *_args):
        """Return a labeled summary for the requested search."""
        return f"{name} summary"

    async def synthesize(_context, _query, _history, summaries, _sources):
        """Confirm both findings reached answer synthesis."""
        assert len(summaries) == 2
        return "Combined answer [1-2]"

    agent.planner.plan = plan
    agent.synthesizer.synthesize = synthesize
    monkeypatch.setattr(
        "src.features.rag.chat.agents.orchestrator.summarize_sources", summarize
    )
    context = Context(asyncio.Queue())

    result = asyncio.run(agent.run_agent(context, StartEvent()))

    assert started == {"web", "docs"}
    assert result.response == "Combined answer [1-2]"
    assert [source.reference_id for source in result.sources] == [1, 2]


def test_orchestrator_answers_hello_without_fallback():
    """Send a simple greeting through orchestration and answer synthesis."""
    factory = AgentFactory(
        llm=TestModel(custom_result_text="Hello!"),
        provider="test",
    )
    reporter = FakeReporter()
    deps = OrchestratorDeps(
        agent_factory=factory,
        web_search=None,
        doc_search=None,
        code_sandbox=CodeSandboxTool(),
        vision_runner=None,
        reporter=reporter,
        user=None,
        session_id=None,
    )
    agent = OrchestratorAgent(deps, OrchestratorInput(query="hello"))

    async def plan_greeting(*_args):
        return IntentPlan()

    agent.planner.plan = plan_greeting
    result = asyncio.run(agent.run_agent(Context(asyncio.Queue()), StartEvent()))

    assert result.response == "Hello!"
