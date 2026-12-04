from types import SimpleNamespace

from flask import Flask

from src.api.conversation import _chat_title_source, _ensure_chat_title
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


def test_chat_title_source_uses_latest_user_message_from_history():
    history = [
        {"role": "user", "content": "Earlier question"},
        {"role": "assistant", "content": "Earlier answer"},
        {"role": "user", "content": "Latest question"},
    ]

    assert _chat_title_source({}, history) == "Latest question"
    assert _chat_title_source({"user_question": "Current question"}, history) == (
        "Current question"
    )


def test_fallback_chat_title_is_persisted_before_execution():
    class ChatManager:
        saved = None

        def get(self, user_email, chat_id):
            return {"name": "", "messages": []}

        def save(self, user_email, chat_id, payload):
            self.saved = (user_email, chat_id, payload)

    chat_manager = ChatManager()
    app = Flask(__name__)
    with app.test_request_context():
        from flask import g

        g.chat_manager = chat_manager
        _ensure_chat_title(
            SimpleNamespace(email="user@example.com"),
            "chat-id",
            {"user_question": "How do I configure SSO?"},
        )

    assert chat_manager.saved[:2] == ("user@example.com", "chat-id")
    assert chat_manager.saved[2]["chat_name"] == "How do I configure SSO"
    assert chat_manager.saved[2]["last_edit"]
