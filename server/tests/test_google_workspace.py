"""Tests for Workspace preferences, credential encryption, and HITL policy."""

import asyncio
import json
from datetime import UTC, datetime

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from config.settings import SettingsManager
from src.api.conversation import _parse_chat_interaction_request
from src.features.rag.chat.tools.google_workspace import (
    WorkspaceNotConfigured,
    _get_credentials,
    disconnect_google_account,
    get_user_preferences,
    save_user_preferences,
    workspace_tool_requires_approval,
)
from src.shared.connectors.postgres.models import (
    GoogleWorkspaceAccountRecord,
    GoogleWorkspaceOAuthStateRecord,
    UserPreferencesRecord,
)


class SQLiteDatabase:
    def __init__(self):
        self.engine = create_engine("sqlite:///:memory:")
        self.session_factory = sessionmaker(
            bind=self.engine, expire_on_commit=False
        )
        UserPreferencesRecord.__table__.create(self.engine)
        GoogleWorkspaceAccountRecord.__table__.create(self.engine)
        GoogleWorkspaceOAuthStateRecord.__table__.create(self.engine)

    def session(self):
        class SessionContext:
            def __enter__(inner_self):
                inner_self.session = self.session_factory.begin()
                return inner_self.session.__enter__()

            def __exit__(inner_self, exc_type, exc_value, traceback):
                return inner_self.session.__exit__(exc_type, exc_value, traceback)

        return SessionContext()


def test_workspace_preferences_are_per_user_and_admin_gated(monkeypatch):
    """Persist the integration opt-in and refuse it when deployment disables it."""
    db = SQLiteDatabase()
    system = SettingsManager.get_instance().get_settings().system
    monkeypatch.setattr(system, "enable_google_workspace", True)
    saved = save_user_preferences(
        db,
        "person@example.com",
        {"ui_language": "it", "google_workspace_enabled": True},
    )
    assert saved == {
        "ui_language": "it",
        "google_workspace_enabled": True,
        "mcp_allowed_paths": [],
    }
    assert get_user_preferences(db, "person@example.com")["google_workspace_enabled"]
    assert get_user_preferences(db, "other@example.com") == {"mcp_allowed_paths": []}

    monkeypatch.setattr(system, "enable_google_workspace", False)
    with pytest.raises(WorkspaceNotConfigured):
        save_user_preferences(
            db, "other@example.com", {"google_workspace_enabled": True}
        )


def test_legacy_gateway_chat_request_accepts_workspace_opt_in():
    request = _parse_chat_interaction_request(
        {
            "invoke": "chat",
            "selected_language": "en",
            "user_question": "Summarize my latest email",
            "use_google_workspace": True,
        }
    )
    assert request.use_google_workspace is True


def test_workspace_credentials_are_encrypted_per_application_user(monkeypatch):
    """Load only the connected user's decryptable Workspace credentials."""
    db = SQLiteDatabase()
    key = Fernet.generate_key().decode()
    monkeypatch.setenv("GOOGLE_WORKSPACE_TOKEN_ENCRYPTION_KEY", key)
    raw_credentials = {
        "token": "access-token-private",
        "refresh_token": "refresh-token-private",
        "client_id": "client-id",
        "client_secret": "client-secret-private",
        "scopes": ["openid"],
    }
    from src.features.rag.chat.tools.google_workspace import _fernet

    encrypted = _fernet().encrypt(
        json.dumps(
            {
                "owner_email": "person@example.com",
                "google_email": "workspace@example.com",
                "credentials": raw_credentials,
            }
        ).encode()
    ).decode()
    with db.session() as session:
        session.add(
            GoogleWorkspaceAccountRecord(
                user_email="person@example.com",
                google_email="workspace@example.com",
                encrypted_credentials=encrypted,
                connected_at=datetime.now(UTC),
            )
        )

    email, credentials = _get_credentials(db, "person@example.com")
    assert email == "workspace@example.com"
    assert credentials == raw_credentials
    with db.session() as session:
        stored = session.scalar(
            select(GoogleWorkspaceAccountRecord).where(
                GoogleWorkspaceAccountRecord.user_email == "person@example.com"
            )
        )
        assert "access-token-private" not in stored.encrypted_credentials
        assert "refresh-token-private" not in stored.encrypted_credentials
    with pytest.raises(WorkspaceNotConfigured):
        _get_credentials(db, "other@example.com")


def test_disconnect_deletes_account_and_only_that_users_pending_oauth_states(
    monkeypatch,
):
    """Disconnect removes the user's grant and cancels their pending OAuth flows."""
    db = SQLiteDatabase()
    monkeypatch.delenv("GOOGLE_WORKSPACE_TOKEN_ENCRYPTION_KEY", raising=False)
    with db.session() as session:
        session.add(
            GoogleWorkspaceAccountRecord(
                user_email="person@example.com",
                google_email="workspace@example.com",
                encrypted_credentials="encrypted-grant",
                connected_at=datetime.now(UTC),
            )
        )
        session.add_all(
            [
                GoogleWorkspaceOAuthStateRecord(
                    state="person-state",
                    user_email="person@example.com",
                    code_verifier="person-verifier",
                    return_to="/settings",
                    created_at=datetime.now(UTC),
                ),
                GoogleWorkspaceOAuthStateRecord(
                    state="other-state",
                    user_email="other@example.com",
                    code_verifier="other-verifier",
                    return_to="/settings",
                    created_at=datetime.now(UTC),
                ),
            ]
        )

    asyncio.run(disconnect_google_account(db, "person@example.com"))

    with db.session() as session:
        assert session.get(GoogleWorkspaceAccountRecord, "person@example.com") is None
        assert session.get(GoogleWorkspaceOAuthStateRecord, "person-state") is None
        assert session.get(GoogleWorkspaceOAuthStateRecord, "other-state") is not None


@pytest.mark.parametrize(
    ("name", "should_require"),
    [
        ("get_gmail_message_content", True),
        ("get_gmail_thread_content", True),
        ("get_gmail_messages_content_batch", True),
        ("search_gmail_messages", False),
        ("create_drive_file", True),
        ("batch_modify_gmail_message_labels", True),
        ("get_calendar_events", False),
        ("new_workspace_operation", True),
    ],
)
def test_workspace_approval_classifier(name, should_require):
    assert workspace_tool_requires_approval(name) is should_require
