from contextlib import contextmanager

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker
from src.shared.logging.logger import DebugLogger

from config.settings import SettingsManager

settings = SettingsManager.get_instance().get_settings()


class PostgresManager:
    def __init__(self, engine=None, logger: DebugLogger | None = None):
        """Initialize the PostgresManager instance."""
        self.logger = logger or DebugLogger(
            class_name=self.__class__.__name__, main_feature="DATABASE"
        )
        self.engine = engine or create_engine(settings.postgres.url, pool_pre_ping=True)
        self._session_factory = sessionmaker(bind=self.engine, expire_on_commit=False)

    def initialize(self) -> None:
        """Verify that the separately managed Alembic schema is initialized."""
        if not inspect(self.engine).has_table("alembic_version"):
            raise RuntimeError(
                "Database schema is not migrated. Run `python DB_initialization.py` "
                "or `alembic upgrade head` before starting application services."
            )
        with self.engine.connect() as connection:
            revision = connection.execute(
                text("SELECT version_num FROM alembic_version LIMIT 1")
            ).scalar_one_or_none()
        if not revision:
            raise RuntimeError(
                "Alembic has no applied revision. Run `alembic upgrade head` "
                "before starting application services."
            )

    @contextmanager
    def session(self):
        """Create a database session."""
        with self._session_factory.begin() as session:
            yield session

    def config_log(self, user: str | None) -> None:
        """Set the logging context for a database operation."""
        self.logger.set_user(user)
        self.logger.set_class_name(self.__class__.__name__)
        self.logger.set_main_feature("DATABASE")


_default_manager = None


def get_postgres_manager() -> PostgresManager:
    """Return postgres manager."""
    global _default_manager
    if _default_manager is None:
        _default_manager = PostgresManager()
    return _default_manager
