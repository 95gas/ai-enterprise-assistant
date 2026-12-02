import pytest
from llama_index.embeddings.openai import OpenAIEmbedding

from src.common.models.manager import ModelManager
from src.common.models.openrouter import OpenRouterLLM
from config.settings import SettingsManager

settings = SettingsManager.get_instance().get_settings()

@pytest.fixture
def manager():
    instance = ModelManager()
    # Reset the cached embedder so each test starts from a clean state.
    instance._openrouter_embed_model = None
    instance._openrouter_embed_key = None
    return instance


@pytest.fixture
def openrouter_credentials(monkeypatch):
    config = settings.models_secrets.openrouter
    monkeypatch.setattr(config, "api_key", "test-key")
    monkeypatch.setattr(config, "api_base", "https://openrouter.ai/api/v1")
    monkeypatch.setattr(config, "site_url", "https://example.test")
    monkeypatch.setattr(config, "app_name", "Enterprise Assistant")
    return config


def test_openrouter_llm_uses_free_router_and_attribution_headers(manager, openrouter_credentials):
    llm = manager.openrouter_llm("openrouter/free", context_window=200000)

    assert isinstance(llm, OpenRouterLLM)
    assert llm.model == "openrouter/free"
    assert llm.api_base == openrouter_credentials.api_base
    assert llm.metadata.context_window == 200000
    assert llm.metadata.is_chat_model is True
    assert llm.default_headers == {
        "HTTP-Referer": "https://example.test",
        "X-Title": "Enterprise Assistant",
    }


def test_openrouter_embedder_uses_nemotron_and_requested_dimensions(manager, openrouter_credentials):
    embedder = manager.openrouter_embedder(
        "nvidia/nemotron-3.5-embed-8b:free",
        embedding_dimensions=4096,
    )

    assert isinstance(embedder, OpenAIEmbedding)
    assert embedder.model_name == "nvidia/nemotron-3.5-embed-8b:free"
    assert embedder.dimensions == 4096
    assert embedder.additional_kwargs["dimensions"] == 4096
    assert embedder.api_base == openrouter_credentials.api_base
    assert embedder.default_headers == {
        "HTTP-Referer": "https://example.test",
        "X-Title": "Enterprise Assistant",
    }


def test_get_model_builds_configured_free_models(manager, openrouter_credentials):
    chat = manager.get_model_from_config(settings.llm_synthesis)
    embedder = manager.get_model_from_config(settings.embedder)

    assert isinstance(chat, OpenRouterLLM)
    assert chat.model == settings.llm_synthesis.model_name
    assert isinstance(embedder, OpenAIEmbedding)
    assert embedder.model_name == settings.embedder.model_name
    assert embedder.dimensions == settings.embedder.embedding_dimensions


def test_get_model_from_config_builds_the_document_llm(manager, openrouter_credentials):
    llm = manager.get_model_from_config(settings.llm_doc)

    assert isinstance(llm, OpenRouterLLM)
    assert llm.model == settings.llm_doc.model_name
    assert llm.metadata.context_window == settings.llm_doc.context_window


def test_openrouter_models_require_an_api_key(manager, monkeypatch):
    monkeypatch.setattr(settings.models_secrets.openrouter, "api_key", None)

    with pytest.raises(ValueError, match="OPENROUTER_API_KEY"):
        manager.openrouter_llm("openrouter/free")
    with pytest.raises(ValueError, match="OPENROUTER_API_KEY"):
        manager.openrouter_embedder("nvidia/nemotron-3.5-embed-8b:free")
