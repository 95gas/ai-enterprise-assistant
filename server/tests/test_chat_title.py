from src.services.chat.workflows.base import _normalize_chat_name


def test_normalize_chat_name_rejects_prompt_labels():
    query = "How does the evaluation pipeline score generated answers?"
    fallback = "How does the evaluation pipeline score generated answers"
    assert _normalize_chat_name("Conversation Title Generation Request", query) == fallback
    assert _normalize_chat_name("Title: ---", query) == fallback


def test_normalize_chat_name_keeps_concise_titles():
    assert _normalize_chat_name(
        "Evaluation pipeline metrics",
        "How does the evaluation pipeline score generated answers?",
    ) == "Evaluation pipeline metrics"
