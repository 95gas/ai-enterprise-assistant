import pytest

from src.agents.code_agent_config import (
    is_code_agent_enabled,
    is_code_agent_web_search_enabled,
    require_code_agent_enabled,
)


def test_code_agent_is_disabled_by_default(monkeypatch):
    monkeypatch.delenv("SMOLAGENTS_CODE_AGENT_ENABLED", raising=False)

    assert not is_code_agent_enabled()
    with pytest.raises(RuntimeError, match="CodeAgent is disabled"):
        require_code_agent_enabled()


@pytest.mark.parametrize("value", ["1", "true", "YES"])
def test_code_agent_can_be_enabled_explicitly(monkeypatch, value):
    monkeypatch.setenv("SMOLAGENTS_CODE_AGENT_ENABLED", value)

    assert is_code_agent_enabled()
    require_code_agent_enabled()


def test_code_agent_search_respects_deployment_and_user_permissions(monkeypatch):
    monkeypatch.setenv("SMOLAGENTS_CODE_AGENT_WEB_SEARCH_ENABLED", "false")

    assert not is_code_agent_web_search_enabled(user_search_allowed=True)
    assert not is_code_agent_web_search_enabled(user_search_allowed=False)

    monkeypatch.setenv("SMOLAGENTS_CODE_AGENT_WEB_SEARCH_ENABLED", "true")
    assert is_code_agent_web_search_enabled(user_search_allowed=True)
    assert not is_code_agent_web_search_enabled(user_search_allowed=False)
