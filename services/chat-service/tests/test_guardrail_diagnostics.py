import asyncio
import inspect
import logging
from types import SimpleNamespace

import pytest
from nemoguardrails.actions import action as nemo_action
from src.shared.privacy.nemo_guardrails import (
    _LAST_GUARDRAIL_CATEGORIES,
    GuardrailViolation,
    NemoGuardrailsService,
    _capture_llama_guard_metadata,
    _normalize_policy_categories,
)


def test_normalize_policy_categories_accepts_only_public_category_codes():
    assert _normalize_policy_categories(
        ["s14", "S7: privacy", "other", "S14", "S15", "S13"]
    ) == (
        "S14",
        "S7",
        "S13",
    )
    assert _normalize_policy_categories([]) == ()
    assert _normalize_policy_categories(None) == ()


def test_nemo_action_wrapper_captures_only_category_codes():
    @nemo_action(name="llama_guard_check_output")
    async def action(context=None):
        return SimpleNamespace(
            metadata={"policy_violations": ["s14", "S7 privacy"]},
            content="do not retain this response",
        )

    async def run():
        wrapped = _capture_llama_guard_metadata(action)
        assert inspect.signature(wrapped) == inspect.signature(action)
        assert wrapped.action_meta == action.action_meta
        outcome = await wrapped()
        assert outcome.content == "do not retain this response"
        assert _LAST_GUARDRAIL_CATEGORIES.get() == ("S14", "S7")

    asyncio.run(run())


def test_blocked_result_logs_and_carries_category_diagnostic(caplog):
    class BlockingRails:
        async def check_async(self, messages, rail_types=None):
            _LAST_GUARDRAIL_CATEGORIES.set(("S14",))
            return SimpleNamespace(
                status="blocked",
                rail="llama guard check output",
            )

    guardrails = NemoGuardrailsService(rails=BlockingRails())

    with (
        caplog.at_level(logging.WARNING),
        pytest.raises(GuardrailViolation) as raised,
    ):
        asyncio.run(guardrails.check_output("summarize README", "blocked output"))

    violation = raised.value
    assert violation.stage == "output"
    assert violation.rail == "llama guard check output"
    assert violation.categories == ("S14",)
    assert violation.assessment == "category_returned"
    assert "categories=S14" in caplog.text


def test_blocked_result_with_empty_assessment_logs_unknown_category(caplog):
    class BlockingRails:
        async def check_async(self, messages, rail_types=None):
            _LAST_GUARDRAIL_CATEGORIES.set(())
            return SimpleNamespace(status="blocked", rail="llama guard check output")

    guardrails = NemoGuardrailsService(rails=BlockingRails())

    with (
        caplog.at_level(logging.WARNING),
        pytest.raises(GuardrailViolation) as raised,
    ):
        asyncio.run(guardrails.check_output("summarize README", "blocked output"))

    assert raised.value.categories == ()
    assert raised.value.assessment == "category_unavailable"
    assert "categories=unknown" in caplog.text
    assert "assessment=category_unavailable" in caplog.text
