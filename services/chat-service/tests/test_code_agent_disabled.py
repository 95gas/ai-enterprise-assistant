import pytest

from src.agents.code_agent_config import require_code_agent_enabled


def test_code_agent_is_disabled_by_default(monkeypatch):
    monkeypatch.delenv("SMOLAGENTS_CODE_AGENT_ENABLED", raising=False)

    with pytest.raises(RuntimeError, match="CodeAgent is disabled"):
        require_code_agent_enabled()
