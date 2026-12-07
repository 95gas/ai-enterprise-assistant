from pathlib import Path

from alembic import command
from alembic.config import Config

from config.settings import SettingsManager


if __name__ == "__main__":
    migration_config = Path(__file__).parent / "src/shared/connectors/postgres/alembic.ini"
    config = Config(str(migration_config))
    database_url = SettingsManager.get_instance().get_settings().postgres.url
    config.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))
    command.upgrade(config, "head")
