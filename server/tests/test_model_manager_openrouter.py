import pytest

from src.shared.models.manager import ModelManager
from src.shared.models.manager import EmbeddingModel
from src.shared.models.pydantic_ai_adapter import OpenRouterPydanticAIModel
from config.settings import SettingsManager

settings = SettingsManager.get_instance().get_settings()


@pytest.fixture
def manager():
    """Provide the test model manager fixture."""
    instance = ModelManager()
    instance._embedding_models = {}
    return instance


@pytest.fixture
def openrouter_credentials(monkeypatch):
    """Configure test credentials for OpenRouter."""
    config = settings.models_secrets.openrouter
    monkeypatch.setattr(config, "api_key", "test-key")
    monkeypatch.setattr(config, "api_base", "https://openrouter.ai/api/v1")
    monkeypatch.setattr(config, "site_url", "https://example.test")
    monkeypatch.setattr(config, "app_name", "Enterprise Assistant")
    return config


def test_openrouter_llm_uses_free_router_and_attribution_headers(
    manager, openrouter_credentials
):
    """Test that openrouter llm uses free router and attribution headers."""
    llm = manager.openrouter_llm("openrouter/free", context_window=200000)

    assert isinstance(llm, OpenRouterPydanticAIModel)
    assert llm.model_name == "openrouter/free"
    assert llm.default_headers == {
        "HTTP-Referer": "https://example.test",
        "X-Title": "Enterprise Assistant",
    }


def test_openrouter_embedder_uses_nemotron_and_requested_dimensions(
    manager, openrouter_credentials
):
    """Test that openrouter embedder uses nemotron and requested dimensions."""
    embedder = manager.openrouter_embedder(
        "nvidia/nemotron-3.5-embed-8b:free",
        embedding_dimensions=4096,
    )

    assert isinstance(embedder, EmbeddingModel)
    assert embedder.model_name == "nvidia/nemotron-3.5-embed-8b:free"
    assert embedder.dimensions == 4096
    assert str(embedder.client.base_url).rstrip(
        "/"
    ) == openrouter_credentials.api_base.rstrip("/")
    assert {
        key: embedder.client.default_headers[key] for key in ("HTTP-Referer", "X-Title")
    } == {
        "HTTP-Referer": "https://example.test",
        "X-Title": "Enterprise Assistant",
    }


def test_get_model_builds_configured_free_models(manager, openrouter_credentials):
    """Test that get model builds configured free models."""
    chat = manager.get_model_from_config(settings.llm_synthesis)
    embedder = manager.get_model_from_config(settings.embedder)

    assert isinstance(chat, OpenRouterPydanticAIModel)
    assert chat.model_name == settings.llm_synthesis.model_name.removeprefix(
        "openrouter:"
    )
    assert isinstance(embedder, EmbeddingModel)
    assert embedder.model_name == settings.embedder.model_name.removeprefix(
        "openrouter:"
    )
    assert embedder.dimensions == settings.embedder.embedding_dimensions


def test_get_model_from_config_builds_the_document_llm(manager, openrouter_credentials):
    """Test that get model from config builds the document llm."""
    llm = manager.get_model_from_config(settings.llm_doc)

    assert isinstance(llm, OpenRouterPydanticAIModel)
    assert llm.model_name == settings.llm_doc.model_name.removeprefix("openrouter:")


def test_openrouter_models_require_an_api_key(manager, monkeypatch):
    """Test that openrouter models require an api key."""
    monkeypatch.setattr(settings.models_secrets.openrouter, "api_key", None)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)

    with pytest.raises(ValueError, match="OPENROUTER_API_KEY"):
        manager.openrouter_llm("openrouter/free")
    with pytest.raises(ValueError, match="OPENROUTER_API_KEY"):
        manager.openrouter_embedder("nvidia/nemotron-3.5-embed-8b:free")
