import sys

from scripts import create_user
from src.services.authentication.hashing import PasswordHasher


def test_create_user_hashes_password_before_saving(monkeypatch):
    """Test that create user hashes password before saving."""
    saved = {}

    class FakeManager:
        def initialize(self):
            """Initialize the fake service manager."""
            pass

    class FakeUserRepo:
        def __init__(self, _manager):
            """Initialize this test helper."""
            pass

        def save(self, user):
            """Save the user in the fake repository."""
            saved["user"] = user

    monkeypatch.setattr(
        sys,
        "argv",
        ["create_user", "--email", "test@example.com", "--name", "Test"],
    )
    monkeypatch.setattr(create_user, "getpass", lambda _prompt: "test-password")
    monkeypatch.setattr(create_user, "get_postgres_manager", FakeManager)
    monkeypatch.setattr(create_user, "UserRepo", FakeUserRepo)

    create_user.main()

    stored_password = saved["user"].password
    assert stored_password.startswith("pbkdf2_sha256$")
    assert PasswordHasher.verify_password("test-password", stored_password)
    assert saved["user"].permissions.upload_common is False
    assert saved["user"].permissions.upload_private is False


def test_create_user_can_grant_upload_permissions(monkeypatch):
    """Test that create user can grant upload permissions."""
    saved = {}

    class FakeManager:
        def initialize(self):
            """Initialize the fake service manager."""
            pass

    class FakeUserRepo:
        def __init__(self, _manager):
            """Initialize this test helper."""
            pass

        def save(self, user):
            """Save the user in the fake repository."""
            saved["user"] = user

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "create_user",
            "--email",
            "uploader@example.com",
            "--name",
            "Uploader",
            "--upload-common",
            "--upload-private",
        ],
    )
    monkeypatch.setattr(create_user, "getpass", lambda _prompt: "test-password")
    monkeypatch.setattr(create_user, "get_postgres_manager", FakeManager)
    monkeypatch.setattr(create_user, "UserRepo", FakeUserRepo)

    create_user.main()

    assert saved["user"].permissions.upload_common is True
    assert saved["user"].permissions.upload_private is True
