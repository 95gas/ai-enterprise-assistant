import asyncio
from types import SimpleNamespace

import pytest

from src.features.rag.chat.agents import smolagents_code_agent as code_agent
from src.features.rag.chat.shared.hitl.gate import HITLApprovalRequired, HITLGate
from src.features.rag.chat.tools.smolagents_web_search import (
    SmolagentsWebSearchTool,
)


def test_workspace_validation_normalizes_and_bounds_files():
    assert code_agent.validate_workspace_files({r"src\main.py": "print('ok')"}) == {
        "src/main.py": "print('ok')"
    }
    with pytest.raises(ValueError, match="Invalid workspace path"):
        code_agent.validate_workspace_files({"../outside.py": "print(1)"})
    with pytest.raises(ValueError, match="size limit"):
        code_agent.validate_workspace_files(
            {"main.py": "x" * (code_agent.MAX_WORKSPACE_FILE_BYTES + 1)}
        )


def test_python_artifact_fence_and_plain_python_fence_are_downloadable():
    artifact = "Before\n```python-file\nprint('hi')\n```\nAfter"
    assert code_agent._extract_python_artifact(artifact) == (
        "generated_code.py",
        "print('hi')",
    )
    assert code_agent._extract_python_artifact("```python\nprint('ok')\n```") == (
        "generated_code.py",
        "print('ok')",
    )
    assert code_agent._extract_python_artifact("no code") is None


def test_agent_builder_uses_docker_and_smolagents_web_search(monkeypatch):
    calls = {}

    class FakeSearchTool:
        def __init__(self, **kwargs):
            calls["search_kwargs"] = kwargs

    class FakeAgent:
        def __init__(self, **kwargs):
            calls.update(kwargs)

    monkeypatch.setattr(code_agent, "SmolagentsWebSearchTool", FakeSearchTool)
    config = SimpleNamespace(model_name="provider/model", provider="openrouter")
    model = object()

    code_agent._build_agent(
        config,
        web_search_enabled=True,
        agent_class=FakeAgent,
        model=model,
    )

    assert calls["search_kwargs"] == {}
    assert calls["model"] is model
    assert calls["executor_type"] == "docker"
    assert calls["max_steps"] == code_agent.MAX_CODE_AGENT_STEPS
    assert calls["executor_kwargs"]["container_run_kwargs"]["read_only"] is True
    assert calls["executor_kwargs"]["container_run_kwargs"]["cap_drop"] == ["ALL"]
    assert calls["executor_kwargs"]["container_run_kwargs"]["network_mode"] == (
        "ai-enterprise-smolagents-search"
    )
    assert "smolagents==1.26.0" in code_agent._sandbox_dockerfile()
    assert "numpy==2.2.6" in code_agent._sandbox_dockerfile()
    assert "pillow==10.4.0" in code_agent._sandbox_dockerfile()
    assert "pytest==8.3.5" in code_agent._sandbox_dockerfile()


def test_model_adapter_uses_openrouter_configuration(monkeypatch):
    monkeypatch.setattr(
        code_agent.settings.models_secrets.openrouter, "api_key", "test-openrouter-key"
    )
    model = code_agent._openrouter_model(code_agent.settings.llm_code)

    assert model.model_id == code_agent.settings.llm_code.model_name
    assert str(model.client.base_url).rstrip("/") == (
        code_agent.settings.models_secrets.openrouter.api_base.rstrip("/")
    )


def test_search_tool_is_serializable_and_uses_only_stdlib_remote_dependencies():
    tool = SmolagentsWebSearchTool()
    definition = tool.to_dict()
    assert definition["name"] == "web_search"
    assert "urlopen" in definition["code"]
    assert "requests" not in definition["requirements"]
    assert "urllib" not in definition["requirements"]
    remote_namespace = {}
    exec(definition["code"], remote_namespace)  # noqa: S102
    assert remote_namespace["SmolagentsWebSearchTool"]().name == "web_search"


class _Reporter:
    def __init__(self):
        self.events = []

    def start(self, *args, **kwargs):
        self.events.append(("start", args, kwargs))
        return "progress-1"

    def complete(self, *args, **kwargs):
        self.events.append(("complete", args, kwargs))

    def error(self, *args, **kwargs):
        self.events.append(("error", args, kwargs))


def test_code_agent_requires_chat_scoped_approval_and_cleans_executor():
    gate = HITLGate()
    reporter = _Reporter()
    calls = []

    class FakeAgent:
        def run(self, _task, **kwargs):
            calls.append(("run", kwargs))
            return SimpleNamespace(
                output="Example:\n```python\ndef answer(): return 42\n```",
                token_usage=SimpleNamespace(input_tokens=10, output_tokens=5),
            )

        def cleanup(self):
            calls.append(("cleanup",))

    class Factory:
        token_recorder = None

    builder_calls = []
    approval_ids = []

    def builder(_config, **kwargs):
        builder_calls.append(kwargs)
        return FakeAgent()

    async def execute(approval_id=None):
        return await code_agent.run_smolagents_code_agent(
            Factory(),
            "Write a function that returns 42",
            [],
            {"input.py": "VALUE = 42"},
            "",
            "alice@example.com",
            "chat-1",
            approval_id,
            reporter,
            web_search_enabled=True,
            hitl_gate=gate,
            agent_builder=builder,
        )

    async def scenario():
        with pytest.raises(HITLApprovalRequired) as required:
            await execute()
        approval_ids.append(required.value.approval_id)
        gate.approve(required.value.approval_id, decided_by="alice@example.com")
        return await execute(required.value.approval_id)

    output = asyncio.run(scenario())

    assert "```python-file\ndef answer(): return 42\n```" in output
    assert builder_calls == [{"web_search_enabled": True}]
    assert calls[0] == ("run", {"return_full_result": True})
    assert calls[1] == ("cleanup",)
    assert gate.get_request(approval_ids[0]).status == "consumed"
    assert reporter.events[-1][0] == "complete"


def test_code_agent_rejects_approval_from_another_chat():
    gate = HITLGate()

    async def request():
        await gate.require_approval(
            "run_code_agent",
            {"task": "task", "workspace": {}},
            user="alice@example.com",
            chat_id="chat-1",
            explicit_user_approval=True,
        )

    with pytest.raises(HITLApprovalRequired) as required:
        asyncio.run(request())
    assert gate.get_request(required.value.approval_id).chat_id == "chat-1"
    assert gate.get_request(required.value.approval_id).user == "alice@example.com"
