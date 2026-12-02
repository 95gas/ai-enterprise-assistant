import asyncio

from config.settings import SettingsManager
from src.features.chat.workflows.chat_workflow import BaseWorkflow, _normalize_chat_name


def test_normalize_chat_name_rejects_prompt_labels():
    """Test that normalize chat name rejects prompt labels."""
    query = "How does the evaluation pipeline score generated answers?"
    fallback = "How does the evaluation pipeline score generated answers"
    assert (
        _normalize_chat_name("Conversation Title Generation Request", query) == fallback
    )
    assert _normalize_chat_name("Title: ---", query) == fallback


def test_normalize_chat_name_keeps_concise_titles():
    """Test that normalize chat name keeps concise titles."""
    assert (
        _normalize_chat_name(
            "Evaluation pipeline metrics",
            "How does the evaluation pipeline score generated answers?",
        )
        == "Evaluation pipeline metrics"
    )


def test_generate_chat_name_uses_configured_model_and_inline_prompts():
    """Test that generate chat name uses configured model and inline prompts."""
    settings = SettingsManager.get_instance().get_settings()
    captured = {}

    class FakeWorkflow:
        logger = type("Logger", (), {"info": staticmethod(lambda _message: None)})()

        async def _chat(self, **kwargs):
            """Provide chat for the test."""
            captured.update(kwargs)
            return "Evaluation pipeline metrics"

    title = asyncio.run(
        BaseWorkflow.generate_chat_name(
            FakeWorkflow(),
            chat_history=[],
            chat_name_source="How are answers evaluated?",
        )
    )

    assert title == "Evaluation pipeline metrics"
    assert captured["llm_config"] is settings.llm_chat_name
    assert "Write a concise conversation title" in captured["prompt"]
    assert captured["messages"][0].content == (
        "User message:\nHow are answers evaluated?"
    )
