import os
from pathlib import Path

import pytest

from config.settings import (
    CONFIG_DIR,
    LLMConfig,
    PostgresSettings,
    Settings,
    SettingsManager,
)
from src.utils.env_loader import EnvLoader

settings = SettingsManager.get_instance().get_settings()


def test_pipeline_yaml_files_populate_typed_settings(monkeypatch):
    monkeypatch.delenv("STORAGE_PATH", raising=False)

    assert settings.theme == "askme"
    assert settings.system.port == 8080
    assert settings.system.allowed_origins == [
        "http://localhost:5173",
        "http://172.26.255.2:5173",
        "http://172.26.255.3:5173",
    ]
    assert settings.CHUNK_SIZE == 256
    assert settings.CHUNK_OVERLAP == 0
    assert settings.s3.structure_config == CONFIG_DIR / "storage.yaml"
    expected_storage_path = settings.storage_path or Path.home() / "ask_storage" / "docs"
    assert settings.STORAGE_PATH == expected_storage_path
    assert settings.credentials.default_values.tot_token_limit == 10000
    models = settings.models_info
    assert models.chat_models[0].provider == "openrouter"
    assert models.providers["openrouter"]["free_chat"]["actual_model_name"] == (
        "openrouter:openai/gpt-6-luna"
    )
    assert models.embedder_model.provider == "openrouter"
    assert models.providers["openrouter"]["free_embedder"]["actual_model_name"] == (
        "qwen/qwen3-embedding-8b"
    )
    assert models.providers["openrouter"]["free_embedder"]["embedding_dimensions"] == 4096
    # The local Hugging Face demo models remain available as an alternative.
    assert models.providers["huggingface"]["demo_embedder"]["embedding_dimensions"] == 384
    assert settings.s3.url == "http://localhost:8333"
    assert settings.llm_intent.model_name == "openai/gpt-6-luna"
    assert settings.llm_intent.provider == "openrouter"
    assert settings.llm_intent is not settings.llm_searchweb
    assert settings.llm_searchweb is not settings.llm_searchdocs
    for llm_name in (
        "llm_intent",
        "llm_searchweb",
        "llm_searchdocs",
        "llm_readfiles",
        "llm_vision",
        "llm_markdown",
        "llm_code",
        "llm_synthesis",
    ):
        llm_config = getattr(settings, llm_name)
        assert isinstance(llm_config, LLMConfig)
        assert llm_config.system_prompt.strip()
        assert llm_config.user_prompt.strip()
    assert settings.CHAT_HISTORY_BUFFER_SIZE == 8192
    assert settings.WEB_SEARCH_TOP_PAGES == 5


def test_llm_settings_reject_conflicting_reasoning_options():
    with pytest.raises(ValueError, match="cannot be combined"):
        LLMConfig(reasoning_effort="low", reasoning_max_tokens=256)
    assert LLMConfig(
        reasoning_max_tokens=256,
        reasoning_exclude=True,
    ).get_reasoning_config() == {
        "max_tokens": 256,
        "exclude": True,
    }


def test_settings_manager_is_a_singleton():
    first = SettingsManager.get_instance()
    second = SettingsManager()

    assert first is second
    assert first.get_settings() is second.get_settings()


def test_environment_values_override_pipeline_yaml(monkeypatch):
    monkeypatch.setenv("DEVICE", "cpu")
    monkeypatch.setenv("STORAGE_PATH", "custom-docs")
    monkeypatch.setenv("S3_URL", "http://s3.example.test:8333")

    configured = Settings()

    assert configured.system.device == "cpu"
    assert configured.STORAGE_PATH == Path("custom-docs")
    assert configured.s3.url == "http://s3.example.test:8333"


def test_postgres_components_override_legacy_database_url(tmp_path):
    env_file = tmp_path / "secrets.env"
    env_file.write_text(
        "DATABASE_URL=postgresql+psycopg://old:old@localhost:5432/old\n"
        "POSTGRES_HOST=localhost\n"
        "POSTGRES_PORT=5433\n"
        "POSTGRES_DB=demo\n"
        "POSTGRES_USER=demo\n"
        "POSTGRES_PASSWORD=demo\n",
        encoding="utf-8",
    )

    configured = PostgresSettings(_env_file=env_file)

    assert configured.url == "postgresql+psycopg://demo:demo@localhost:5433/demo"


def test_legacy_database_url_is_supported_without_shared_postgres_values(tmp_path, monkeypatch):
    for key in (
        "DATABASE_URL",
        "POSTGRES_HOST",
        "POSTGRES_PORT",
        "POSTGRES_DB",
        "POSTGRES_USER",
        "POSTGRES_PASSWORD",
    ):
        monkeypatch.delenv(key, raising=False)

    legacy_env = tmp_path / "legacy.env"
    legacy_env.write_text(
        "DATABASE_URL=postgresql+psycopg://old:old@db.example.test:5432/old\n",
        encoding="utf-8",
    )

    configured = PostgresSettings(_env_file=legacy_env)

    assert configured.url == "postgresql+psycopg://old:old@db.example.test:5432/old"


def test_env_loader_loads_configured_environment_file(tmp_path, monkeypatch):
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "secrets.env").write_text(
        "POSTGRES_USER=demo\nOPENAI_API_KEY=local-key\n",
        encoding="utf-8",
    )
    for key in ("POSTGRES_USER", "OPENAI_API_KEY"):
        monkeypatch.delenv(key, raising=False)

    loader = EnvLoader(config_dir)
    loader.load_env_files()

    assert os.environ["POSTGRES_USER"] == "demo"
    assert os.environ["OPENAI_API_KEY"] == "local-key"
