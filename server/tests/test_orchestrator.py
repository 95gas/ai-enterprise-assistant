import asyncio
import base64
import io
import json
from types import SimpleNamespace

import openpyxl
import pytest
from pydantic_ai.messages import ModelRequest, UserPromptPart
from pydantic_ai.models import ModelRequestParameters
from pydantic_ai.models.test import TestModel

from src.shared.models.pydantic_ai_adapter import (
    OpenRouterPydanticAIModel,
    build_pydantic_ai_model,
    to_pydantic_ai_messages,
)
from src.shared.models.manager import ModelManager
from features.rag.chat.agents import planning as planning_module
from features.rag.chat.agents import tool_execution as tool_execution_module
from features.rag.chat.components import code_sandbox
from features.rag.chat.agents.orchestrator import OrchestratorAgent
import features.rag.chat.agents.orchestrator as orchestrator
import features.rag.chat.components.attachments as attachments
from features.rag.chat.components.hitl import HITLApprovalRequired, HITLGate
from features.rag.chat.agents.planning import IntentPlan
from features.rag.chat.schemas.schemas import Source


class DummyDBManager:
    pass


def create_agent(tmp_path, monkeypatch):
    """Create agent for the test."""
    monkeypatch.setattr(
        "features.rag.chat.workflows.chat_workflow.STORAGE_CHATS",
        tmp_path,
    )
    return OrchestratorAgent(
        llm=TestModel(),
        provider="openai",
        db_manager=DummyDBManager(),
        chat_id="chat-test",
        user="alice@example.test",
    )


def test_pydantic_ai_adapter_preserves_model_and_converts_messages():
    """Test that pydantic ai adapter preserves model and converts messages."""
    model = TestModel()
    assert build_pydantic_ai_model(model) is model

    messages = to_pydantic_ai_messages(
        [
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": "hello"},
        ]
    )
    assert len(messages) == 2


def test_pydantic_ai_adapter_strips_provider_prefix_from_model_name():
    """Test that pydantic ai adapter strips provider prefix from model name."""
    model = build_pydantic_ai_model(
        provider="openrouter",
        model_name="openrouter:openai/gpt-6-luna",
    )

    assert isinstance(model, OpenRouterPydanticAIModel)
    assert model.model_name == "openai/gpt-6-luna"


def test_answer_synthesis_emits_completed_progress(tmp_path, monkeypatch):
    """Test that answer synthesis emits completed progress."""
    workflow = create_agent(tmp_path, monkeypatch)

    class FakeResult:
        async def stream_text(self):
            """Yield the configured text chunks."""
            yield "A grounded answer."

    class FakeRun:
        async def __aenter__(self):
            """Enter the asynchronous test context manager."""
            return FakeResult()

        async def __aexit__(self, *_args):
            """Exit the asynchronous test context manager."""
            return None

    class FakeAgent:
        def run_stream(self, *_args, **_kwargs):
            """Return a fake streaming result."""
            return FakeRun()

    monkeypatch.setattr(workflow, "_build_agent", lambda **_kwargs: FakeAgent())
    events = []
    ctx = SimpleNamespace(write_event_to_stream=events.append)

    answer = asyncio.run(workflow._synthesize(ctx, "question", [], [], []))

    progress = [
        event for event in events if getattr(event, "progress_phase", None) is not None
    ]
    assert answer == "A grounded answer."
    assert [event.progress_phase for event in progress] == ["start", "complete"]
    assert progress[-1].progress_tool_name == "answer_synthesis"


def test_openrouter_adapter_forwards_reasoning_body(monkeypatch):
    """Test that openrouter adapter forwards reasoning body."""
    model = OpenRouterPydanticAIModel(
        "openrouter/free",
        base_url="https://openrouter.ai/api/v1",
        api_key="test-key",
    )
    captured = {}
    response = object()

    async def fake_create(**kwargs):
        """Create the fake provider response."""
        captured.update(kwargs)
        return response

    monkeypatch.setattr(model.client.chat.completions, "create", fake_create)
    result = asyncio.run(
        model._completions_create(
            [ModelRequest(parts=[UserPromptPart("hello")])],
            False,
            {
                "temperature": 0.0,
                "max_tokens": 1500,
                "extra_body": {"reasoning": {"effort": "low"}},
            },
            ModelRequestParameters(
                function_tools=[], allow_text_result=True, result_tools=[]
            ),
        )
    )

    assert result is response
    assert captured["extra_body"] == {"reasoning": {"effort": "low"}}
    assert captured["max_tokens"] == 1500


def test_openrouter_adapter_uses_empty_extra_body_for_sdk_options(monkeypatch):
    """Test that openrouter adapter uses empty extra body for sdk options."""
    model = OpenRouterPydanticAIModel(
        "openrouter/free",
        base_url="https://openrouter.ai/api/v1",
        api_key="test-key",
    )
    captured = {}

    async def fake_post(*_args, **kwargs):
        """Return the fake HTTP response."""
        captured.update(kwargs)
        return object()

    monkeypatch.setattr(model.client.chat.completions, "_post", fake_post)
    asyncio.run(
        model._completions_create(
            [ModelRequest(parts=[UserPromptPart("hello")])],
            False,
            {},
            ModelRequestParameters(
                function_tools=[], allow_text_result=True, result_tools=[]
            ),
        )
    )

    assert captured["options"]["extra_json"] == {}


def test_subagents_use_the_configured_intent_model_and_settings(tmp_path, monkeypatch):
    """Test that subagents use the configured intent model and settings."""
    workflow = create_agent(tmp_path, monkeypatch)
    captured = {}

    class FakeAgent:
        def __init__(self, **kwargs):
            """Initialize this test helper."""
            captured.update(kwargs)

    monkeypatch.setattr(planning_module, "Agent", FakeAgent)
    monkeypatch.setattr(
        planning_module,
        "build_pydantic_ai_model",
        lambda llm, provider, model_name: (llm, provider, model_name),
    )

    config = orchestrator.settings.llm_intent
    workflow._build_agent(llm_config=config, name="ConfiguredAgent")

    assert captured["model"] == (
        workflow._llm,
        config.provider,
        config.model_name,
    )
    assert captured["system_prompt"] == config.system_prompt
    assert captured["model_settings"] == {
        "temperature": config.temperature,
        "max_tokens": config.max_tokens,
        "extra_body": {
            "usage": {"include": True},
            "reasoning": {"effort": "low"},
        },
    }


def test_image_reader_uses_the_configured_file_reader_model(monkeypatch):
    """Test that image reader uses the configured file reader model."""
    manager = object.__new__(ModelManager)
    config = orchestrator.settings.llm_vision
    captured = {}
    monkeypatch.setattr(
        manager,
        "openrouter_llm",
        lambda **kwargs: captured.update(kwargs) or object(),
    )

    manager.get_agent_vision_model()

    assert captured == {
        "model_name": config.model_name,
        "context_window": 200000,
        "temperature": config.temperature,
        "max_tokens": config.max_tokens,
        "additional_kwargs": {"reasoning": {"effort": config.reasoning_effort}},
    }


def test_workspace_validation_rejects_traversal_and_bounds_code():
    """Test that workspace validation rejects traversal and bounds code."""
    assert code_sandbox.validate_workspace("python", "print('ok')") == {
        "main.py": "print('ok')"
    }

    with pytest.raises(ValueError, match="Invalid workspace path"):
        code_sandbox.validate_workspace("python", "", {"../outside.py": "print(1)"})
    with pytest.raises(ValueError, match="Unsupported language"):
        code_sandbox.validate_workspace("bash", "echo unsafe")
    with pytest.raises(ValueError, match="size limit"):
        code_sandbox.validate_workspace(
            "python", "x" * (code_sandbox.MAX_FILE_BYTES + 1)
        )
    with pytest.raises(ValueError, match="provided as a map"):
        code_sandbox.validate_workspace_files(["main.py"])
    with pytest.raises(ValueError, match="at most 2 files"):
        code_sandbox.validate_workspace_files(
            {
                "one.py": "",
                "two.py": "",
                "three.py": "",
            }
        )


def test_run_code_waits_for_runner_result_and_cleans_job_files(tmp_path, monkeypatch):
    """Test that run code waits for runner result and cleans job files."""
    monkeypatch.setenv("CODE_SANDBOX_JOBS_DIR", str(tmp_path))

    async def fake_sleep(_):
        """Record a fake sleep without delaying the test."""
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


def test_code_specialist_requires_approval_before_sandbox(tmp_path, monkeypatch):
    """Test that code specialist requires approval before sandbox."""
    workflow = create_agent(tmp_path, monkeypatch)
    gate = HITLGate(auto_approve=False)
    monkeypatch.setattr(tool_execution_module, "default_hitl_gate", gate)
    calls = []

    class FakeAgent:
        def __init__(self, *_args, **_kwargs):
            """Initialize this test helper."""
            pass

        async def run(self, *_args, **_kwargs):
            """Run the fake workflow."""
            return SimpleNamespace(data="```python\nprint('safe')\n```")

    async def fake_run_code(**kwargs):
        """Return the fake code execution result."""
        calls.append(kwargs)
        return "Sandbox run passed."

    monkeypatch.setattr(planning_module, "Agent", FakeAgent)
    monkeypatch.setattr(planning_module, "build_pydantic_ai_model", lambda *a, **k: None)
    monkeypatch.setattr(tool_execution_module, "run_code", fake_run_code)
    ctx = SimpleNamespace(write_event_to_stream=lambda _event: None)

    async def invoke():
        """Record the fake tool invocation."""
        with pytest.raises(HITLApprovalRequired) as exc_info:
            await workflow._generate_code(
                ctx, "Run this Python code", [], {}, approval_id=None
            )
        assert calls == []
        gate.approve(exc_info.value.approval_id)
        return await workflow._generate_code(
            ctx,
            "Run this Python code",
            [],
            {},
            approval_id=exc_info.value.approval_id,
        )

    result = asyncio.run(invoke())
    assert "Sandbox run passed." in result
    assert calls == [
        {
            "language": "python",
            "code": "",
            "files": {"main.py": "print('safe')"},
            "run_tests": False,
        }
    ]


def test_markdown_writer_saves_a_bounded_plain_markdown_filename(tmp_path, monkeypatch):
    """Test that markdown writer saves a bounded plain markdown filename."""
    workflow = create_agent(tmp_path, monkeypatch)
    generated_files = []
    workflow._save_generated_file(
        "summary.md", "# Summary\n\nGenerated content.", generated_files
    )

    assert (tmp_path / "chat-test" / "summary.md").read_text() == (
        "# Summary\n\nGenerated content."
    )
    assert generated_files == ["summary.md"]
    with pytest.raises(ValueError, match="plain .md filename"):
        workflow._save_generated_file("../summary.md", "text", generated_files)


def test_synthesizer_streams_the_final_cumulative_answer(tmp_path, monkeypatch):
    """Test that synthesizer streams the final cumulative answer."""
    workflow = create_agent(tmp_path, monkeypatch)
    streamed_text = ["The answer", "The answer is 42."]

    class FakeStreamResult:
        async def __aenter__(self):
            """Enter the asynchronous test context manager."""
            return self

        async def __aexit__(self, *_):
            """Exit the asynchronous test context manager."""
            return False

        async def stream_text(self):
            """Yield the configured text chunks."""
            for text in streamed_text:
                yield text

    class FakeAgent:
        def __init__(self, *_args, **_kwargs):
            """Initialize this test helper."""
            pass

        def run_stream(self, *_args, **_kwargs):
            """Return a fake streaming result."""
            return FakeStreamResult()

    monkeypatch.setattr(planning_module, "Agent", FakeAgent)
    monkeypatch.setattr(
        planning_module, "build_pydantic_ai_model", lambda *args, **kwargs: None
    )
    events = []
    ctx = SimpleNamespace(write_event_to_stream=events.append)

    answer = asyncio.run(workflow._synthesize(ctx, "What is the answer?", [], [], []))

    assert answer == streamed_text[-1]
    assert [event.msg for event in events if event.is_answer] == streamed_text


def test_orchestrator_returns_synthesized_answer_for_a_direct_request(
    tmp_path, monkeypatch
):
    """Test that orchestrator returns synthesized answer for a direct request."""
    workflow = create_agent(tmp_path, monkeypatch)

    class FakeStreamResult:
        async def __aenter__(self):
            """Enter the asynchronous test context manager."""
            return self

        async def __aexit__(self, *_):
            """Exit the asynchronous test context manager."""
            return False

        async def stream_text(self):
            """Yield the configured text chunks."""
            yield "The answer is ready."

    class FakeAgent:
        def __init__(self, *, name, **_kwargs):
            """Initialize this test helper."""
            self.name = name

        async def run(self, *_args, **_kwargs):
            """Run the fake workflow."""
            return SimpleNamespace(data=IntentPlan())

        def run_stream(self, *_args, **_kwargs):
            """Return a fake streaming result."""
            return FakeStreamResult()

    monkeypatch.setattr(planning_module, "Agent", FakeAgent)
    monkeypatch.setattr(
        planning_module, "build_pydantic_ai_model", lambda *args, **kwargs: None
    )
    monkeypatch.setattr(workflow.tokenizer, "count", lambda _text: 1)
    monkeypatch.setattr(workflow, "save_tokens", lambda *_args, **_kwargs: None)
    events = []
    ctx = SimpleNamespace(write_event_to_stream=events.append)
    ev = SimpleNamespace(
        chat_history=[SimpleNamespace(role="user", content="Say hello")],
    )

    response = asyncio.run(workflow.run_agent(ctx, ev))

    assert response.response == "The answer is ready."
    assert any(event.msg == response.response for event in events if event.is_answer)


def test_synthesizer_has_a_user_facing_fallback_when_model_is_blank(
    tmp_path, monkeypatch
):
    """Test that synthesizer has a user facing fallback when model is blank."""
    workflow = create_agent(tmp_path, monkeypatch)

    class FakeStreamResult:
        async def __aenter__(self):
            """Enter the asynchronous test context manager."""
            return self

        async def __aexit__(self, *_):
            """Exit the asynchronous test context manager."""
            return False

        async def stream_text(self):
            """Yield the configured text chunks."""
            if False:
                yield ""

    class FakeAgent:
        def __init__(self, *_args, **_kwargs):
            """Initialize this test helper."""
            pass

        def run_stream(self, *_args, **_kwargs):
            """Return a fake streaming result."""
            return FakeStreamResult()

    monkeypatch.setattr(planning_module, "Agent", FakeAgent)
    monkeypatch.setattr(
        planning_module, "build_pydantic_ai_model", lambda *args, **kwargs: None
    )
    answer = asyncio.run(
        workflow._synthesize(
            SimpleNamespace(write_event_to_stream=lambda _event: None),
            "Summarize this",
            [],
            [("File reader", "The document is about testing.")],
            [],
        )
    )

    assert "The document is about testing." in answer


def test_router_selects_requested_specialists_and_respects_policy(
    tmp_path, monkeypatch
):
    """Test that router selects requested specialists and respects policy."""
    workflow = create_agent(tmp_path, monkeypatch)

    class FakeAgent:
        def __init__(self, *_args, **_kwargs):
            """Initialize this test helper."""
            pass

        async def run(self, *_args, **_kwargs):
            """Run the fake workflow."""
            return SimpleNamespace(
                data=IntentPlan(
                    actions=["write_markdown", "code", "document_search", "web_search"]
                )
            )

    monkeypatch.setattr(planning_module, "Agent", FakeAgent)
    monkeypatch.setattr(
        planning_module, "build_pydantic_ai_model", lambda *args, **kwargs: None
    )
    events = []
    ctx = SimpleNamespace(write_event_to_stream=events.append)
    ev = SimpleNamespace(
        web_search=False,
        doc_search=True,
    )

    plan = asyncio.run(
        workflow._plan(
            ctx,
            "Generate a Python script, write a markdown summary, and search the web",
            [],
            [],
            ev,
        )
    )

    assert plan.actions == ["write_markdown", "code", "document_search"]
    assert all("web_search" not in event.progress_message for event in events)


def test_independent_specialists_run_concurrently(tmp_path, monkeypatch):
    """Test that independent specialists run concurrently."""
    workflow = create_agent(tmp_path, monkeypatch)
    started = set()
    both_started = asyncio.Event()
    captured_summaries = []

    async def fake_plan(*_args):
        """Return the planned specialist tasks."""
        return IntentPlan(
            actions=["web_search", "document_search"],
            search_query="shared query",
        )

    async def fake_specialist(name, *_args):
        """Return a result for the fake specialist."""
        started.add(name)
        if len(started) == 2:
            both_started.set()
        await asyncio.wait_for(both_started.wait(), timeout=1)
        return f"{name} summary"

    async def fake_synthesize(_ctx, _query, _history, summaries, _sources):
        """Synthesize a response from the fake specialist results."""
        captured_summaries.extend(summaries)
        return "Combined answer"

    monkeypatch.setattr(workflow, "_plan", fake_plan)
    monkeypatch.setattr(
        workflow,
        "_web_research",
        lambda *args: fake_specialist("web", *args),
    )
    monkeypatch.setattr(
        workflow,
        "_document_research",
        lambda *args: fake_specialist("documents", *args),
    )
    monkeypatch.setattr(workflow, "_synthesize", fake_synthesize)
    monkeypatch.setattr(workflow.tokenizer, "count", lambda _text: 1)
    monkeypatch.setattr(workflow, "save_tokens", lambda *_args, **_kwargs: None)

    response = asyncio.run(
        asyncio.wait_for(
            workflow.run_agent(
                SimpleNamespace(write_event_to_stream=lambda _event: None),
                SimpleNamespace(
                    chat_history=[SimpleNamespace(role="user", content="Find this")],
                    web_search=True,
                    doc_search=True,
                ),
            ),
            timeout=1.5,
        )
    )

    assert response.response == "Combined answer"
    assert started == {"web", "documents"}
    assert captured_summaries == [
        ("Web research", "web summary"),
        ("Document search", "documents summary"),
    ]


def test_code_uses_uploaded_file_findings_before_generation(tmp_path, monkeypatch):
    """Test that code uses uploaded file findings before generation."""
    workflow = create_agent(tmp_path, monkeypatch)
    calls = []
    received_context = []

    async def fake_plan(*_args):
        """Return the planned specialist tasks."""
        return IntentPlan(actions=["read_files", "code"])

    async def fake_read_files(*_args):
        """Return the uploaded files used by the test."""
        calls.append("files")
        return "The CSV has columns name and score."

    async def fake_generate_code(
        _ctx, _query, _history, _workspace, _approval_id, context
    ):
        """Return generated code for the test."""
        calls.append("code")
        received_context.append(context)
        return "Generated code."

    async def fake_synthesize(*_args):
        """Synthesize a response from the fake specialist results."""
        return "Answer."

    monkeypatch.setattr(workflow, "_plan", fake_plan)
    monkeypatch.setattr(workflow, "_read_files", fake_read_files)
    monkeypatch.setattr(workflow, "_generate_code", fake_generate_code)
    monkeypatch.setattr(workflow, "_synthesize", fake_synthesize)
    monkeypatch.setattr(workflow.tokenizer, "count", lambda _text: 1)
    monkeypatch.setattr(workflow, "save_tokens", lambda *_args, **_kwargs: None)
    upload = {
        "filename": "scores.csv",
        "media_type": "text/csv",
        "content_base64": base64.b64encode(b"name,score\nAda,99").decode("ascii"),
    }

    response = asyncio.run(
        workflow.run_agent(
            SimpleNamespace(write_event_to_stream=lambda _event: None),
            SimpleNamespace(
                chat_history=[SimpleNamespace(role="user", content="Generate code")],
                uploaded_files=[upload],
            ),
        )
    )

    assert response.response == "Answer."
    assert calls == ["files", "code"]
    assert received_context == ["Uploaded files:\nThe CSV has columns name and score."]


def test_web_research_uses_searxng_and_obeys_configured_top_page_limit(
    tmp_path, monkeypatch
):
    """Test that web research uses searxng and obeys configured top page limit."""
    workflow = create_agent(tmp_path, monkeypatch)
    monkeypatch.setattr(orchestrator.settings, "WEB_SEARCH_TOP_PAGES", 2)
    monkeypatch.setattr(orchestrator.settings, "SEARXNG_URL", "http://searx.test/")
    requested = []

    class FakeResponse:
        def raise_for_status(self):
            """Raise an error when the fake response is unsuccessful."""
            pass

        def json(self):
            """Return the fake response body as JSON."""
            return {
                "results": [
                    {
                        "url": f"https://example.test/{n}",
                        "title": f"Page {n}",
                        "content": "Evidence",
                    }
                    for n in range(5)
                ]
            }

    class FakeAsyncClient:
        def __init__(self, timeout):
            """Initialize this test helper."""
            assert timeout == 15.0

        async def __aenter__(self):
            """Enter the asynchronous test context manager."""
            return self

        async def __aexit__(self, *_args):
            """Exit the asynchronous test context manager."""
            pass

        async def get(self, url, params):
            """Return the fake HTTP response for the requested URL."""
            requested.append((url, params))
            return FakeResponse()

    async def summarize(_name, _query, sources, _config):
        """Summarize the supplied test sources."""
        assert len(sources) == 2
        return "The results describe the topic. [1]"

    monkeypatch.setattr(orchestrator.httpx, "AsyncClient", FakeAsyncClient)
    monkeypatch.setattr(workflow, "_summarize_sources", summarize)
    state = {"sources": [], "next_reference_id": 1}
    ctx = SimpleNamespace(write_event_to_stream=lambda _event: None)

    summary = asyncio.run(workflow._web_research(ctx, "topic", state))

    assert requested == [("http://searx.test/search", {"q": "topic", "format": "json"})]
    assert len(state["sources"]) == 2
    assert state["sources"][0].uri == "https://example.test/0"
    assert summary == "The results describe the topic. [1]"


def test_attachment_extraction_reads_csv_and_workbook():
    """Test that attachment extraction reads csv and workbook."""
    csv_file = attachments.ChatAttachment("table.csv", b"name,value\nalpha,1\nbeta,2")
    csv_result = attachments.extract_chat_attachment(csv_file)
    assert "alpha | 1" in csv_result.text

    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "Sales"
    sheet.append(["region", "total"])
    sheet.append(["North", 5])
    output = io.BytesIO()
    workbook.save(output)
    xlsx_file = attachments.ChatAttachment("report.xlsx", output.getvalue())

    xlsx_result = attachments.extract_chat_attachment(xlsx_file)
    assert "Sheet: Sales" in xlsx_result.text
    assert "North | 5" in xlsx_result.text


def test_markdown_chat_attachment_is_decoded_as_text():
    """Test that markdown chat attachment is decoded as text."""
    content = b"# RAG system guardrails\n\nKeep the source context intact."
    payload = [
        {
            "filename": "rag_system_guardrails.md",
            "media_type": "text/markdown",
            "content_base64": base64.b64encode(content).decode("ascii"),
        }
    ]

    decoded = attachments.decode_chat_attachments(payload)
    extracted = attachments.extract_chat_attachment(decoded[0])

    assert extracted.filename == "rag_system_guardrails.md"
    assert extracted.text == content.decode("utf-8")


def test_attachment_payload_is_validated_and_decoded():
    """Test that attachment payload is validated and decoded."""
    payload = [
        {
            "filename": "notes.txt",
            "media_type": "text/plain",
            "content_base64": base64.b64encode(b"hello").decode("ascii"),
        }
    ]
    decoded = attachments.decode_chat_attachments(payload)
    assert decoded == [attachments.ChatAttachment("notes.txt", b"hello")]

    with pytest.raises(ValueError, match="Unsupported uploaded file type"):
        attachments.decode_chat_attachments(
            [
                {
                    "filename": "payload.exe",
                    "content_base64": base64.b64encode(b"no").decode("ascii"),
                }
            ]
        )

    text_attachments = [
        attachments.ChatAttachment(f"notes-{index}.txt", b"text") for index in range(3)
    ]
    assert attachments.code_workspace_from_attachments(text_attachments) == {}


def test_appending_sources_assigns_stable_reference_numbers():
    """Test that appending sources assigns stable reference numbers."""
    state = {"sources": [], "next_reference_id": 1}
    source = Source(
        type="web",
        filename="Example",
        text="Evidence",
        id="source-id",
    )
    OrchestratorAgent._append_sources(state, [source])
    OrchestratorAgent._append_sources(state, [source])

    assert source.reference_id == 1
    assert len(state["sources"]) == 1


def test_response_sources_include_only_cited_references():
    """Test that response sources include only cited references."""
    sources = [
        Source(
            type="web",
            filename=f"Source {reference_id}",
            id=f"source-{reference_id}",
            reference_id=reference_id,
        )
        for reference_id in range(1, 6)
    ]

    cited = OrchestratorAgent._cited_sources(
        "Evidence from [2] and [4–5], but not [99].",
        sources,
    )

    assert [source.reference_id for source in cited] == [2, 4, 5]
