import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic_ai.models.test import TestModel

from src.common.models.pydantic_ai_adapter import (
    build_pydantic_ai_model,
    to_pydantic_ai_messages,
)
from src.services.chat import code_sandbox
from src.services.chat.agents import tool_agent
from src.services.chat.agents.tool_agent import ToolAgent
from src.services.chat.hitl import HITLApprovalRequired, HITLGate


class DummyDBManager:
    pass


def test_pydantic_ai_adapter_preserves_model_and_converts_messages():
    model = TestModel()
    assert build_pydantic_ai_model(model) is model

    messages = to_pydantic_ai_messages([
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": "hello"},
    ])
    assert len(messages) == 2


def test_workspace_validation_rejects_traversal_and_bounds_code():
    assert code_sandbox.validate_workspace("python", "print('ok')") == {
        "main.py": "print('ok')"
    }

    with pytest.raises(ValueError, match="Invalid workspace path"):
        code_sandbox.validate_workspace("python", "", {"../outside.py": "print(1)"})
    with pytest.raises(ValueError, match="Unsupported language"):
        code_sandbox.validate_workspace("bash", "echo unsafe")
    with pytest.raises(ValueError, match="size limit"):
        code_sandbox.validate_workspace("python", "x" * (code_sandbox.MAX_FILE_BYTES + 1))
    with pytest.raises(ValueError, match="provided as a map"):
        code_sandbox.validate_workspace_files(["main.py"])
    assert code_sandbox.validate_workspace("python", "print('ok')", {
        "helper.py": "VALUE = 1",
        "test_helper.py": "assert True",
    }) == {
        "helper.py": "VALUE = 1",
        "test_helper.py": "assert True",
        "main.py": "print('ok')",
    }
    with pytest.raises(ValueError, match="at most 2 files"):
        code_sandbox.validate_workspace_files({
            "one.py": "",
            "two.py": "",
            "three.py": "",
        })


def test_run_code_waits_for_runner_result_and_cleans_job_files(tmp_path, monkeypatch):
    monkeypatch.setenv("CODE_SANDBOX_JOBS_DIR", str(tmp_path))

    async def fake_sleep(_):
        requests = list((tmp_path / "requests").glob("*.json"))
        assert len(requests) == 1
        job = json.loads(requests[0].read_text(encoding="utf-8"))
        result_path = tmp_path / "results" / f"{job['job_id']}.json"
        result_path.write_text(json.dumps({
            "exit_code": 0,
            "timed_out": False,
            "command": "python main.py",
            "output": "ok",
        }), encoding="utf-8")

    monkeypatch.setattr(code_sandbox.asyncio, "sleep", fake_sleep)
    result = asyncio.run(code_sandbox.run_code(language="python", code="print('ok')"))

    assert "passed" in result
    assert "ok" in result
    assert not list((tmp_path / "requests").glob("*.json"))
    assert not list((tmp_path / "results").glob("*.json"))


def test_code_tool_requires_approval_and_runs_only_after_approval(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "src.services.chat.workflows.base.STORAGE_CHATS",
        tmp_path,
    )
    gate = HITLGate(auto_approve=False)
    monkeypatch.setattr(tool_agent, "default_hitl_gate", gate)
    calls = []

    async def fake_run_code(**kwargs):
        calls.append(kwargs)
        return "Sandbox run passed."

    monkeypatch.setattr(tool_agent, "run_code", fake_run_code)
    workflow = ToolAgent(
        llm=TestModel(),
        helper_llm=TestModel(),
        provider="openai",
        db_manager=DummyDBManager(),
        chat_id="chat-code-1",
        user="alice@example.test",
    )
    uploaded_files = {"tests/test_app.py": "def test_app():\n    assert True\n"}
    run_tool = workflow._run_code_tool(
        SimpleNamespace(write_event_to_stream=lambda _event: None),
        None,
        uploaded_files,
    )

    async def invoke():
        with pytest.raises(HITLApprovalRequired) as exc_info:
            await run_tool(language="python", code="print('safe')", run_tests=False)
        assert calls == []
        gate.approve(exc_info.value.approval_id)
        return await run_tool(language="python", code="print('safe')", run_tests=False)

    assert asyncio.run(invoke()) == "Sandbox run passed."
    assert calls == [{
        "language": "python",
        "code": "",
        "files": {
            **uploaded_files,
            "main.py": "print('safe')",
        },
        "run_tests": False,
    }]


def test_latex_report_is_saved_and_downloadable(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "src.services.chat.workflows.base.STORAGE_CHATS",
        tmp_path,
    )
    workflow = ToolAgent(
        llm=TestModel(),
        helper_llm=TestModel(),
        provider="openai",
        db_manager=DummyDBManager(),
        chat_id="chat-report-1",
        user="alice@example.test",
    )
    generated_files = []
    create_report = workflow._create_latex_report_tool(generated_files)
    latex_source = (
        r"\documentclass{article}" "\n"
        r"\begin{document}Hello\end{document}"
    )

    result = asyncio.run(create_report("report.tex", latex_source))

    assert (tmp_path / "chat-report-1" / "report.tex").read_text() == latex_source
    assert result == "Saved LaTeX report report.tex."
    assert generated_files == ["report.tex"]
    with pytest.raises(ValueError, match="plain .tex filename"):
        asyncio.run(create_report("../report.tex", latex_source))


def test_markdown_file_is_saved_for_chat_preview(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "src.services.chat.workflows.base.STORAGE_CHATS",
        tmp_path,
    )
    workflow = ToolAgent(
        llm=TestModel(),
        helper_llm=TestModel(),
        provider="openai",
        db_manager=DummyDBManager(),
        chat_id="chat-markdown-1",
        user="alice@example.test",
    )
    generated_files = []
    create_markdown = workflow._create_markdown_file_tool(generated_files)
    markdown_source = "# Summary\n\nGenerated content."

    result = asyncio.run(create_markdown("summary.md", markdown_source))

    assert result == "Saved Markdown file summary.md."
    assert generated_files == ["summary.md"]
    assert (tmp_path / "chat-markdown-1" / "summary.md").read_text() == markdown_source


def test_approval_id_cannot_authorize_changed_code():
    gate = HITLGate(auto_approve=False)
    with pytest.raises(HITLApprovalRequired) as request:
        asyncio.run(gate.require_approval(
            "run_code",
            {"code": "print('approved')"},
            user="alice@example.test",
            chat_id="chat-code-2",
        ))
    gate.approve(request.value.approval_id)

    with pytest.raises(HITLApprovalRequired) as changed:
        asyncio.run(gate.require_approval(
            "run_code",
            {"code": "print('different')"},
            user="alice@example.test",
            chat_id="chat-code-2",
            approval_id=request.value.approval_id,
        ))
    assert changed.value.approval_id != request.value.approval_id


def test_code_approval_cannot_be_bypassed_by_auto_approve():
    gate = HITLGate(auto_approve=True)

    with pytest.raises(HITLApprovalRequired) as request:
        asyncio.run(gate.require_approval(
            "run_code",
            {"code": "print('safe')"},
            user="alice@example.test",
            chat_id="chat-code-3",
            explicit_user_approval=True,
        ))

    gate.approve(request.value.approval_id)
    consumed = asyncio.run(gate.require_approval(
        "run_code",
        {"code": "print('safe')"},
        user="alice@example.test",
        chat_id="chat-code-3",
        approval_id=request.value.approval_id,
        explicit_user_approval=True,
    ))
    assert consumed.status == "consumed"


def test_agent_returns_the_final_cumulative_streamed_text(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "src.services.chat.workflows.base.STORAGE_CHATS",
        tmp_path,
    )
    streamed_text = ["The answer", "The answer is 42."]

    class FakeStreamResult:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return False

        async def stream_text(self):
            for text in streamed_text:
                yield text

    class FakeAgent:
        def __init__(self, *_args, **_kwargs):
            pass

        def run_stream(self, *_args, **_kwargs):
            return FakeStreamResult()

    monkeypatch.setattr(tool_agent, "Agent", FakeAgent)
    monkeypatch.setattr(tool_agent, "build_pydantic_ai_model", lambda *args, **kwargs: None)

    workflow = ToolAgent(
        llm=TestModel(),
        helper_llm=TestModel(),
        provider="openai",
        db_manager=DummyDBManager(),
        chat_id="chat-stream-1",
        user="alice@example.test",
    )
    monkeypatch.setattr(workflow.tokenizer, "count", lambda _text: 1)
    monkeypatch.setattr(workflow, "save_tokens", lambda *_args, **_kwargs: None)
    events = []
    ctx = SimpleNamespace(write_event_to_stream=events.append)
    ev = SimpleNamespace(
        chat_history=[SimpleNamespace(content="What is the answer?")],
    )

    result = asyncio.run(workflow.run_agent(ctx, ev))

    assert result.response == streamed_text[-1]
    assert [event.msg for event in events if event.is_answer] == streamed_text


def test_web_search_is_described_as_a_per_request_capability():
    disabled_prompt = ToolAgent._system_prompt(SimpleNamespace(web_search=False))
    enabled_prompt = ToolAgent._system_prompt(SimpleNamespace(web_search=True))

    assert "lacks web-search capability globally" in disabled_prompt
    assert "Use web search for current or live information" in enabled_prompt
