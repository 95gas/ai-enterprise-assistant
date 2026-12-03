from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.pool import StaticPool

from config.settings import LLMConfig, SettingsManager
from src.domain.schema.user import User, UserPermissions
from src.shared.connectors.postgres.base import PostgresManager
from src.shared.connectors.postgres.chat import ChatRepo
from src.shared.connectors.postgres.feedback import MessageFeedbackRepo
from src.shared.connectors.postgres.models import (
    AnonymousMessageFeedbackRecord,
    Base,
    ModelLimitRecord,
)
from src.shared.connectors.postgres.token import TokenRepo
from src.shared.connectors.postgres.user import UserRepo

settings = SettingsManager.get_instance().get_settings()


@pytest.fixture
def db_manager():
    """Provide the test database manager fixture."""
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    return PostgresManager(engine=engine)


def test_user_repository_saves_and_loads_user(db_manager):
    """Test that user repository saves and loads user."""
    user = User(
        id="person@example.com",
        password="hashed",
        email="person@example.com",
        name="Person",
        groups=["research"],
        domain="example",
        permissions=UserPermissions(upload_common=True),
        last_login="2026/01/01 00:00:00",
        tot_token_limit=5000,
        tot_limit_reset_period="day",
        expiring_date_trial="2100/12/31 00:00:00",
    )
    repository = UserRepo(db_manager)

    repository.save(user)

    loaded = repository.get("person@example.com")
    assert loaded.email == user.email
    assert loaded.groups == ["research"]
    assert loaded.permissions.upload_common is True
    assert loaded.tot_token_limit == 5000


def test_chat_repository_enforces_owner_on_read_and_delete(db_manager):
    """Test that chat repository enforces owner on read and delete."""
    repository = ChatRepo(db_manager)
    created = repository.add(
        {
            "user": "owner@example.com",
            "chat_name": "A chat",
            "conversation": [{"role": "user", "content": "question"}],
            "creation_date": "2026/01/01 00:00:00",
            "last_edit": "2026/01/01 00:00:00",
        }
    )

    assert repository.get_all("owner@example.com")[0]["_id"] == created["_id"]
    assert repository.get("owner@example.com", created["_id"])["messages"] == [
        {"role": "user", "content": "question"}
    ]
    assert repository.delete("other@example.com", created["_id"]) == {"deleted": 0}
    with pytest.raises(ValueError):
        repository.save(
            "other@example.com",
            created["_id"],
            {"chat_name": "Unauthorized"},
        )
    with pytest.raises(ValueError):
        repository.get("other@example.com", created["_id"])
    assert repository.delete("owner@example.com", created["_id"]) == {"deleted": 1}
    with pytest.raises(ValueError):
        repository.get("owner@example.com", created["_id"])


def test_chat_repository_renames_without_replacing_conversation(db_manager):
    """Test that chat repository renames without replacing conversation."""
    repository = ChatRepo(db_manager)
    created = repository.add(
        {
            "user": "owner@example.com",
            "chat_name": "Before",
            "conversation": [{"role": "user", "content": "keep this"}],
            "creation_date": "2026/01/01 00:00:00",
            "last_edit": "2026/01/01 00:00:00",
        }
    )

    repository.save(
        "owner@example.com",
        created["_id"],
        {"chat_name": "After", "last_edit": "2026/01/02 00:00:00"},
    )

    saved = repository.get("owner@example.com", created["_id"])
    assert saved["name"] == "After"
    assert saved["messages"] == [{"role": "user", "content": "keep this"}]


def test_token_usage_and_model_limits_are_persisted(db_manager):
    """Test that token usage and model limits are persisted."""
    repository = TokenRepo(db_manager)
    repository.save("person@example.com", 3, 5, "model-a", "openai", "CHAT")
    models = [
        {
            "provider": "openai",
            "model_name": "model-a",
            "default_tokens_limit": 100,
            "limit_reset_period": "day",
        }
    ]

    limits = repository.get_limits_info_per_model("person@example.com", models)
    usage = repository.get_overall_tokens_usage_per_model("person@example.com", limits)

    assert limits["model-a"]["openai"]["tokens_limit"] == 100
    assert usage["model-a"]["openai"]["tot_tokens"] == 8
    assert usage["model-a"]["openai"]["tot_tokens_timeframe"] == 8


def test_token_usage_window_normalizes_a_reset_boundary_too_far_in_future(db_manager):
    """Keep the active usage window anchored around now for stale future resets."""
    repository = TokenRepo(db_manager)
    repository.save("person@example.com", 3, 5, "model-a", "openai", "CHAT")
    models = [{"provider": "openai", "model_name": "model-a"}]
    limits = repository.get_limits_info_per_model("person@example.com", models)
    limit = limits["model-a"]["openai"]

    # Simulate a reset boundary more than one daily period ahead. Its computed
    # window would otherwise start in the future and hide the just-saved row.
    future_reset = datetime.now() + timedelta(days=1, hours=1)
    future_reset_text = future_reset.strftime(settings.DATE_FORMAT)
    with db_manager.session() as session:
        record = session.get(ModelLimitRecord, limit["id"])
        record.resetting_datetime = future_reset_text
    limit["resetting_datetime"] = future_reset_text

    repository.check_and_update_resetting_datetime("model-a", limits, "openai")
    usage = repository.get_overall_tokens_usage_per_model("person@example.com", limits)

    normalized_reset = datetime.strptime(
        limit["resetting_datetime"], settings.DATE_FORMAT
    )
    now = datetime.now()
    assert now < normalized_reset <= now + timedelta(days=1)
    assert usage["model-a"]["openai"]["tot_tokens_timeframe"] == 8


def test_reset_datetime_api_serialization_includes_utc_offset():
    """Make reset times unambiguous when the browser parses the API response."""
    local_value = "2026/12/04 22:19:00"
    parsed_value = datetime.strptime(local_value, settings.DATE_FORMAT)

    result = TokenRepo._resetting_datetime_for_api(local_value)

    assert result == parsed_value.astimezone(timezone.utc).isoformat()
    assert result.endswith("+00:00")


def test_message_feedback_is_persisted_without_user_or_chat_identifiers(db_manager):
    """Feedback rows contain only message text, rating, and timestamp."""
    repository = MessageFeedbackRepo(db_manager)
    saved = repository.save_message_feedback(
        user_message="What is the answer?",
        assistant_message="Here it is.",
        rating=1,
    )

    repository.save_message_feedback(
        user_message="What is the answer?",
        assistant_message="Here it is.",
        rating=1,
    )

    assert saved["timestamp"]
    assert set(AnonymousMessageFeedbackRecord.c.keys()) == {
        "user_message",
        "assistant_message",
        "rating",
        "timestamp",
    }
    with db_manager.session() as session:
        records = session.execute(select(AnonymousMessageFeedbackRecord)).mappings()
        feedback = list(records)
    assert len(feedback) == 2
    assert all(record["rating"] == 1 for record in feedback)
    assert all(record["user_message"] == "What is the answer?" for record in feedback)
    assert all(record["assistant_message"] == "Here it is." for record in feedback)


def test_chat_model_status_uses_answer_agent_and_aggregates_task_usage(
    db_manager, monkeypatch
):
    """Test that chat model status uses answer agent and aggregates task usage."""
    monkeypatch.setattr(
        settings,
        "llm_synthesis",
        LLMConfig(model_name="model-a", provider="openai", context_window=8192),
    )
    monkeypatch.setattr(
        settings, "llm_intent", LLMConfig(model_name="model-b", provider="openrouter")
    )
    repository = TokenRepo(db_manager)
    repository.save("person@example.com", 3, 5, "model-a", "openai", "CHAT")
    repository.save("person@example.com", 4, 3, "model-b", "openrouter", "CHAT")

    status = repository.get_chat_model_status("person@example.com")

    assert status["chat_model"]["model"] == "model-a"
    assert status["chat_model"]["context_window"] == 8192
    assert status["chat_model"]["tot_tokens_timeframe"] == 8
    assert status["total_tokens_timeframe"] == 15
    assert any(model["model"] == "model-a" for model in status["models"])
    assert any(model["model"] == "model-b" for model in status["models"])


def test_model_limit_defaults_to_user_token_quota_when_not_configured():
    """Test that model limit defaults to user token quota when not configured."""
    limit = TokenRepo._new_limit({"actual_model_name": "model-a"})

    assert limit["tokens_limit"] == 1000000
    assert limit["limit_reset_period"] == "day"
