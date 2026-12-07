import pytest
from sqlalchemy import create_engine

from src.shared.connectors.postgres.base import PostgresManager
from src.shared.connectors.postgres.chat import ChatRepo
from src.shared.connectors.postgres.models import Base, ChatRecord


@pytest.fixture
def chat_repo():
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    manager = PostgresManager(engine=engine)
    with manager.session() as session:
        session.add_all(
            [
                ChatRecord(
                    id="alice-chat",
                    user_email="alice@example.test",
                    chat_name="Alice",
                    conversation=[],
                    creation_date="",
                    last_edit="2026/01/01 00:00:00",
                ),
                ChatRecord(
                    id="bob-chat",
                    user_email="bob@example.test",
                    chat_name="Bob",
                    conversation=[],
                    creation_date="",
                    last_edit="2026/01/01 00:00:00",
                ),
            ]
        )
    yield ChatRepo(manager)
    engine.dispose()


def test_chat_listing_is_scoped_to_owner(chat_repo):
    chats = chat_repo.get_all("alice@example.test")

    assert [chat["_id"] for chat in chats] == ["alice-chat"]


def test_chat_get_and_update_cannot_cross_user_boundary(chat_repo):
    with pytest.raises(ValueError):
        chat_repo.get("alice@example.test", "bob-chat")
    with pytest.raises(ValueError):
        chat_repo.save("alice@example.test", "bob-chat", {"chat_name": "stolen"})


def test_chat_delete_cannot_cross_user_boundary(chat_repo):
    assert chat_repo.delete("alice@example.test", "bob-chat") == {"deleted": 0}
    assert [chat["_id"] for chat in chat_repo.get_all("bob@example.test")] == [
        "bob-chat"
    ]
