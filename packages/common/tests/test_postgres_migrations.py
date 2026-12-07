from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.orm import Session

from src.shared.connectors.postgres.models import Base, UserRecord

ALEMBIC_INI = (
    "packages/common/src/shared/connectors/postgres/alembic.ini"
)


def _config(database_path) -> Config:
    config = Config(ALEMBIC_INI)
    config.set_main_option(
        "sqlalchemy.url", f"sqlite+pysqlite:///{database_path.as_posix()}"
    )
    return config


def test_initial_migration_creates_schema_and_is_idempotent(tmp_path):
    database_path = tmp_path / "fresh.sqlite"
    config = _config(database_path)

    command.upgrade(config, "head")
    command.upgrade(config, "head")

    engine = create_engine(f"sqlite+pysqlite:///{database_path.as_posix()}")
    tables = set(inspect(engine).get_table_names())
    assert "alembic_version" in tables
    assert "users" in tables
    assert "chats" in tables
    assert "model_limits" in tables
    assert "evaluation_runs" in tables
    engine.dispose()


def test_initial_migration_baselines_existing_create_all_data(tmp_path):
    database_path = tmp_path / "legacy.sqlite"
    engine = create_engine(f"sqlite+pysqlite:///{database_path.as_posix()}")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(
            UserRecord(
                id="existing-user",
                email="existing@example.test",
                password="hashed",
                name="Existing",
                groups=[],
                domain="",
                permissions={},
                last_login="",
                tot_token_limit=100,
                tot_limit_reset_period="day",
                expiring_date_trial="2030/01/01 00:00:00",
            )
        )
        session.commit()
    engine.dispose()

    command.upgrade(_config(database_path), "head")

    engine = create_engine(f"sqlite+pysqlite:///{database_path.as_posix()}")
    with Session(engine) as session:
        user = session.scalar(
            select(UserRecord).where(UserRecord.id == "existing-user")
        )
    assert user is not None
    assert user.email == "existing@example.test"
    engine.dispose()


def test_initial_migration_downgrade_reverses_schema(tmp_path):
    database_path = tmp_path / "rollback.sqlite"
    config = _config(database_path)
    command.upgrade(config, "head")
    command.downgrade(config, "base")

    engine = create_engine(f"sqlite+pysqlite:///{database_path.as_posix()}")
    tables = set(inspect(engine).get_table_names())
    assert "users" not in tables
    assert "chats" not in tables
    engine.dispose()
