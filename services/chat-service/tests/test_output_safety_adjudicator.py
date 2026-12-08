import asyncio
from types import SimpleNamespace

import pytest

from src.features.rag.chat.core import service as chat_service_module
from src.features.rag.chat.core.service import (
    OUTPUT_ADJUDICATION_MAX_CHARS,
    _adjudicate_unavailable_output,
)


@pytest.mark.parametrize(
    ("response", "expected"),
    [
        ("SAFE", True),
        (" safe \n", True),
        ("UNSAFE", False),
        ("SAFE because it looks benign", False),
        (None, False),
    ],
)
def test_adjudicator_requires_an_unambiguous_safe_verdict(
    monkeypatch, response, expected
):
    class FakeAgent:
        async def run(self, prompt):
            return SimpleNamespace(output=response)

    class FakeFactory:
        def __init__(self, llm, provider):
            assert llm == "current-llm"
            assert provider == "openrouter"

        def build(self, config, **kwargs):
            assert kwargs["name"] == "OutputSafetyAdjudicator"
            assert "untrusted data" in kwargs["system_prompt"]
            return FakeAgent()

        @staticmethod
        def output(result):
            return result.output

    monkeypatch.setattr(chat_service_module, "AgentFactory", FakeFactory)

    actual = asyncio.run(
        _adjudicate_unavailable_output(
            "current-llm", "openrouter", "summarize this folder", "Benign summary"
        )
    )

    assert actual is expected


def test_adjudicator_fails_closed_for_long_candidate_without_calling_llm(monkeypatch):
    class ForbiddenFactory:
        def __init__(self, *args, **kwargs):
            pytest.fail("long candidates must not be truncated and adjudicated")

    monkeypatch.setattr(chat_service_module, "AgentFactory", ForbiddenFactory)

    actual = asyncio.run(
        _adjudicate_unavailable_output(
            "current-llm",
            "openrouter",
            "summarize this folder",
            "x" * (OUTPUT_ADJUDICATION_MAX_CHARS + 1),
        )
    )

    assert actual is False


def test_adjudicator_fails_closed_when_llm_call_fails(monkeypatch):
    class FailingAgent:
        async def run(self, prompt):
            raise RuntimeError("model unavailable")

    class FakeFactory:
        def __init__(self, llm, provider):
            pass

        def build(self, config, **kwargs):
            return FailingAgent()

    monkeypatch.setattr(chat_service_module, "AgentFactory", FakeFactory)

    actual = asyncio.run(
        _adjudicate_unavailable_output(
            "current-llm", "openrouter", "summarize this folder", "Benign summary"
        )
    )

    assert actual is False
