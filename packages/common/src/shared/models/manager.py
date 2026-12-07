import os
from types import SimpleNamespace
from typing import Any, Dict, Optional, Union

from google.oauth2 import service_account
from openai import AsyncAzureOpenAI, AsyncOpenAI, AzureOpenAI as SyncAzureOpenAI
from openai import OpenAI as SyncOpenAI
from pydantic_ai.models import Model

from config.settings import EmbedderConfig, LLMConfig, SettingsManager
from src.shared.logging.logger import DebugLogger
from src.shared.models.pydantic_ai_adapter import (
    OpenRouterPydanticAIModel,
    build_pydantic_ai_model,
)

settings = SettingsManager.get_instance().get_settings()
GOOGLE_CREDENTIALS_PATH = settings.GOOGLE_CREDENTIALS_PATH
MODELS_SECRETS = settings.models_secrets
DEVICE = settings.system.device


class EmbeddingModel:
    """Small provider client exposing async and synchronous embedding operations."""

    def __init__(
        self,
        model_name: str,
        provider: str,
        client: Any = None,
        async_client: Any = None,
        dimensions: Optional[int] = None,
        google_client: Any = None,
    ) -> None:
        """Initialize the EmbeddingModel instance."""
        self.model_name = model_name
        self.provider = provider
        self.client = client
        self.async_client = async_client
        self.dimensions = dimensions
        self.google_client = google_client
        self._hf_model = None
        self._hf_tokenizer = None

    def get_query_embedding(self, text: str) -> list[float]:
        """Return query embedding."""
        if self.provider == "google":
            result = self.google_client.models.embed_content(
                model=self.model_name,
                contents=text,
            )
            return result.embeddings[0].values
        if self.provider == "huggingface":
            return self._huggingface_embedding(text)
        params = {"model": self.model_name, "input": text}
        if self.dimensions is not None:
            params["dimensions"] = self.dimensions
        return self.client.embeddings.create(**params).data[0].embedding

    async def aget_text_embedding(self, text: str) -> list[float]:
        """Create text embeddings asynchronously."""
        if self.provider == "google":
            import asyncio

            return await asyncio.to_thread(self.get_query_embedding, text)
        if self.provider == "huggingface":
            import asyncio

            return await asyncio.to_thread(self._huggingface_embedding, text)
        params = {"model": self.model_name, "input": text}
        if self.dimensions is not None:
            params["dimensions"] = self.dimensions
        response = await self.async_client.embeddings.create(**params)
        return response.data[0].embedding

    def _huggingface_embedding(self, text: str) -> list[float]:
        """Create embeddings with the configured Hugging Face model."""
        if self._hf_model is None:
            import torch
            from transformers import AutoModel, AutoTokenizer

            self._hf_tokenizer = AutoTokenizer.from_pretrained(
                self.model_name,
                trust_remote_code=True,
                token=os.getenv("HF_TOKEN"),
            )
            self._hf_model = AutoModel.from_pretrained(
                self.model_name,
                trust_remote_code=True,
                token=os.getenv("HF_TOKEN"),
            ).to(DEVICE)
            self._hf_model.eval()

        import torch

        inputs = self._hf_tokenizer(
            text,
            return_tensors="pt",
            truncation=True,
            padding=True,
        ).to(DEVICE)
        with torch.no_grad():
            output = self._hf_model(**inputs)
            mask = inputs["attention_mask"].unsqueeze(-1)
            pooled = (output.last_hidden_state * mask).sum(dim=1) / mask.sum(dim=1)
            vector = torch.nn.functional.normalize(pooled, p=2, dim=1)
        return vector[0].cpu().tolist()


ModelType = Union[Model, EmbeddingModel]


class ModelManager:
    """Creates PydanticAI models and provider-native embedding clients."""

    _instance = None

    def __new__(cls, *args, **kwargs):
        """Create or return the ModelManager instance."""
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._initialized = False
        return cls._instance

    def __init__(self, logger: DebugLogger = None) -> None:
        """Initialize the ModelManager instance."""
        if self._initialized:
            return
        self.logger = logger or DebugLogger(
            class_name=self.__class__.__name__,
            main_feature="SYSTEM",
        )
        self._embedding_models: dict[
            tuple[str, str, Optional[int]], EmbeddingModel
        ] = {}
        self._initialized = True

    def config_log(self, user: Optional[str]) -> None:
        """Set the logging context for model operations."""
        self.logger.set_user(user)

    @staticmethod
    def _model_name(name: str) -> tuple[Optional[str], str]:
        """Return the configured model name."""
        if ":" not in name:
            return None, name
        provider, model = name.split(":", 1)
        if provider.lower() not in {
            "openrouter",
            "openai",
            "azure",
            "google",
            "huggingface",
        }:
            return None, name
        return provider.lower(), model

    def _openrouter_headers(self) -> Dict[str, str]:
        """Build the headers for an OpenRouter request."""
        config = settings.models_secrets.openrouter
        headers = {}
        if config.site_url:
            headers["HTTP-Referer"] = config.site_url
        if config.app_name:
            headers["X-Title"] = config.app_name
        return headers

    def _require_openrouter_api_key(self) -> str:
        """Require a configured OpenRouter API key."""
        api_key = settings.models_secrets.openrouter.api_key or os.getenv(
            "OPENROUTER_API_KEY"
        )
        if not api_key:
            raise ValueError("OPENROUTER_API_KEY is required for OpenRouter models.")
        return api_key

    def openrouter_llm(
        self,
        model_name: str,
        context_window: Optional[int] = None,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        additional_kwargs: Optional[Dict[str, Any]] = None,
        max_retries: Optional[int] = None,
        timeout: Optional[int] = None,
    ) -> Model:
        """Create the OpenRouter language model client."""
        self._require_openrouter_api_key()
        return build_pydantic_ai_model(
            provider="openrouter",
            model_name=model_name,
        )

    def openrouter_embedder(
        self,
        model_name: str,
        embedding_dimensions: Optional[int] = None,
    ) -> EmbeddingModel:
        """Create the OpenRouter embedding client."""
        return self._create_embedder(
            "openrouter",
            model_name,
            embedding_dimensions,
        )

    def get_agent_vision_model(self) -> Model:
        """Return agent vision model."""
        config = settings.llm_vision
        if (config.provider or "").lower() != "openrouter":
            raise ValueError("The configured image-reading model must use OpenRouter.")
        provider, model_name = self._model_name(config.model_name)
        return self.openrouter_llm(
            model_name=model_name,
            context_window=config.context_window,
            temperature=config.temperature,
            max_tokens=config.max_tokens,
            additional_kwargs={"reasoning": config.get_reasoning_config()}
            if config.get_reasoning_config()
            else {},
        )

    def _create_llm(self, provider: str, model_name: str) -> Model:
        """Create llm."""
        model_name_provider, actual_name = self._model_name(model_name)
        provider = provider.lower() if provider else model_name_provider
        if model_name_provider and provider and model_name_provider != provider:
            raise ValueError(
                f"Model provider '{model_name_provider}' does not match configured provider '{provider}'."
            )
        if not provider:
            raise ValueError(f"No provider configured for model '{model_name}'.")
        if provider == "openrouter":
            return self.openrouter_llm(actual_name)
        if provider == "openai":
            return build_pydantic_ai_model(
                provider="openai",
                model_name=actual_name,
            )
        if provider == "azure":
            return build_pydantic_ai_model(
                provider="azure",
                model_name=actual_name,
            )
        if provider == "google":
            return build_pydantic_ai_model(
                provider="google",
                model_name=actual_name,
            )
        if provider == "huggingface":
            endpoint = os.getenv("HF_INFERENCE_ENDPOINT") or os.getenv(
                "OPENAI_BASE_URL"
            )
            if not endpoint:
                raise ValueError(
                    "HF_INFERENCE_ENDPOINT is required for PydanticAI Hugging Face models."
                )
            return build_pydantic_ai_model(
                llm=SimpleNamespace(
                    api_key=os.getenv("HF_TOKEN", "huggingface-placeholder"),
                    api_base=endpoint,
                ),
                provider="huggingface",
                model_name=actual_name,
            )
        raise ValueError(f"Unsupported LLM provider: {provider}")

    def _create_embedder(
        self,
        provider: str,
        model_name: str,
        dimensions: Optional[int],
    ) -> EmbeddingModel:
        """Create embedder."""
        model_provider, actual_name = self._model_name(model_name)
        provider = provider.lower() if provider else model_provider
        if model_provider and provider and model_provider != provider:
            raise ValueError(
                f"Model provider '{model_provider}' does not match configured provider '{provider}'."
            )
        if not provider:
            raise ValueError(f"No provider configured for model '{model_name}'.")

        cache_key = (provider, actual_name, dimensions)
        if cache_key in self._embedding_models:
            return self._embedding_models[cache_key]

        config = settings.models_secrets
        if provider == "openrouter":
            client_args = {
                "api_key": self._require_openrouter_api_key(),
                "base_url": config.openrouter.api_base,
                "default_headers": self._openrouter_headers() or None,
            }
            embedding = EmbeddingModel(
                actual_name,
                provider,
                client=SyncOpenAI(**client_args),
                async_client=AsyncOpenAI(**client_args),
                dimensions=dimensions,
            )
        elif provider == "openai":
            api_key = (
                config.openai.api_key
                or os.getenv("OPENAI_API_KEY")
                or "openai-placeholder"
            )
            embedding = EmbeddingModel(
                actual_name,
                provider,
                client=SyncOpenAI(api_key=api_key),
                async_client=AsyncOpenAI(api_key=api_key),
                dimensions=dimensions,
            )
        elif provider == "azure":
            args = {
                "api_key": config.azure.embedder_api_key,
                "azure_endpoint": config.azure.endpoint,
                "api_version": config.azure.embedder_api_version,
            }
            embedding = EmbeddingModel(
                actual_name,
                provider,
                client=SyncAzureOpenAI(**args),
                async_client=AsyncAzureOpenAI(**args),
                dimensions=dimensions,
            )
        elif provider == "google":
            from google import genai

            credentials = self.get_google_credentials()
            embedding = EmbeddingModel(
                actual_name,
                provider,
                google_client=genai.Client(
                    vertexai=True,
                    project=config.google.project_id,
                    location=config.google.region_embedder,
                    credentials=credentials,
                ),
                dimensions=dimensions,
            )
        elif provider == "huggingface":
            embedding = EmbeddingModel(
                actual_name,
                provider,
                dimensions=dimensions,
            )
        else:
            raise ValueError(f"Unsupported Embedder provider: {provider}")
        self._embedding_models[cache_key] = embedding
        return embedding

    @staticmethod
    def get_google_credentials():
        """Return google credentials."""
        if not GOOGLE_CREDENTIALS_PATH or not os.path.exists(GOOGLE_CREDENTIALS_PATH):
            return None
        scopes = [
            "https://www.googleapis.com/auth/generative-language",
            "https://www.googleapis.com/auth/cloud-platform",
        ]
        return service_account.Credentials.from_service_account_file(
            GOOGLE_CREDENTIALS_PATH,
            scopes=scopes,
        )

    def get_model_from_config(
        self,
        model_config: Union[LLMConfig, EmbedderConfig],
        **kwargs,
    ) -> ModelType:
        """Return model from config."""
        provider = model_config.provider
        model_name = model_config.model_name
        if isinstance(model_config, EmbedderConfig):
            return self._create_embedder(
                provider,
                model_name,
                model_config.embedding_dimensions,
            )
        model = self._create_llm(provider, model_name)
        if isinstance(model, OpenRouterPydanticAIModel):
            return model
        return model
