import os
from pathlib import Path

from config.settings import CONFIG_DIR, PostgresSettings, Settings, settings
from src.utils.env_loader import EnvLoader


def test_pipeline_yaml_files_populate_typed_settings():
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
    assert settings.STORAGE_PATH == Path.home() / "ask_storage" / "docs"
    assert settings.credentials.default_values.tot_token_limit == 10000
    models = settings.models_info
    assert models.chat_models[0].provider == "openrouter"
    assert models.providers["openrouter"]["free_chat"]["actual_model_name"] == "openrouter/free"
    assert models.embedder_model.provider == "openrouter"
    assert models.providers["openrouter"]["free_embedder"]["actual_model_name"] == (
        "nvidia/nemotron-3.5-embed-8b:free"
    )
    assert models.providers["openrouter"]["free_embedder"]["embedding_dimensions"] == 4096
    # The local Hugging Face demo models remain available as an alternative.
    assert models.providers["huggingface"]["demo_embedder"]["embedding_dimensions"] == 384
    assert settings.s3.url == "http://localhost:8333"
    assert settings.pipeline.llm_for("postgres").request_limit == 15
    assert settings.pipeline.llm_for("postgres").max_retries == 3
    assert settings.pipeline.llm_for("synthesis").temperature == 0.1
    assert settings.pipeline.llm_for("router").max_tokens == 500
    assert settings.pipeline.multimodal.max_retrieved_images == 4
    assert settings.llama_guard.enabled is True
    assert settings.llama_guard.check_input is True
    assert settings.llama_guard.check_output is True
    assert settings.llama_guard.model_name == "openrouter:meta-llama/llama-guard-4-12b"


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


def test_legacy_database_url_is_supported_without_shared_postgres_values(tmp_path):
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
