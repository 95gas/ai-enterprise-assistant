from src.features.rag.chat.agents.orchestrator import normalize_chat_name


def test_normalize_chat_name_rejects_prompt_labels():
    """Use the user query when title generation returns a prompt label."""
    query = "How does the evaluation pipeline score generated answers?"
    fallback = "How does the evaluation pipeline score generated answers"
    assert (
        normalize_chat_name("Conversation Title Generation Request", query) == fallback
    )
    assert normalize_chat_name("Title: ---", query) == fallback


def test_normalize_chat_name_keeps_concise_titles():
    """Preserve a valid concise title generated for the conversation."""
    assert (
        normalize_chat_name(
            "Evaluation pipeline metrics",
            "How does the evaluation pipeline score generated answers?",
        )
        == "Evaluation pipeline metrics"
    )
