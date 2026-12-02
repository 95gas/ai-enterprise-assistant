import os
from typing import Union, Optional, Dict, Any
from google.oauth2 import service_account

from llama_index.embeddings.vertex import VertexTextEmbedding
from llama_index.embeddings.openai import OpenAIEmbedding
from llama_index.embeddings.azure_openai import AzureOpenAIEmbedding
from llama_index.embeddings.huggingface import HuggingFaceEmbedding
from llama_index.llms.google_genai import GoogleGenAI
from llama_index.llms.openai import OpenAI
from llama_index.llms.azure_openai import AzureOpenAI
from llama_index.llms.huggingface import HuggingFaceLLM

from src.common.logging.logger import DebugLogger
from src.common.models.openrouter import OpenRouterLLM
from config.settings import EmbedderConfig, LLMConfig, SettingsManager

settings = SettingsManager.get_instance().get_settings()

GOOGLE_CREDENTIALS_PATH = settings.GOOGLE_CREDENTIALS_PATH
MODELS_SECRETS = settings.models_secrets
DEVICE = settings.system.device


ModelType = Union[
    "OpenAI", "AzureOpenAI", "GoogleGenAI", "HuggingFaceLLM", "OpenRouterLLM",
    "OpenAIEmbedding", "AzureOpenAIEmbedding", "HuggingFaceEmbedding", "VertexTextEmbedding"
]


class ModelManager:
    """
    Creates configured LLM and embedding clients for supported providers.
    """
    _instance = None

    def __new__(cls, *args, **kwargs):
        """
        Override __new__ to implement the singleton pattern.
        Ensures only one instance of ModelManager is ever created
        """
        if cls._instance is None:
            cls._instance = super(ModelManager, cls).__new__(cls)
            cls._instance._initialized = False
        return cls._instance

    def __init__(self, logger: DebugLogger = None) -> None:
        # Check if this instance has already been initialized
        if getattr(self, '_initialized', False):
            return

        self.logger = logger or DebugLogger(class_name=self.__class__.__name__, main_feature="SYSTEM")

        self.azure_deployment_name = MODELS_SECRETS.azure.deployment_name
        self.azure_endpoint = MODELS_SECRETS.azure.endpoint
        self.azure_llm_api_key = MODELS_SECRETS.azure.llm_api_key
        self.azure_llm_api_version = MODELS_SECRETS.azure.llm_api_version
        self.azure_embedding_api_key = MODELS_SECRETS.azure.embedder_api_key
        self.azure_embedding_api_version = MODELS_SECRETS.azure.embedder_api_version

        self.google_project_id = MODELS_SECRETS.google.project_id
        self.google_region_llm = MODELS_SECRETS.google.region_llm
        self.google_region_embedder = MODELS_SECRETS.google.region_embedder

        # Lazily initialized models
        self._google_embed_model = None
        self._openai_embed_model = None
        self._azureopenai_embed_model = None
        self._huggingface_embed_model = None
        self._openrouter_embed_model = None
        self._openrouter_embed_key = None

        # Mark this instance as initialized
        self._initialized = True


    def get_google_credentials(self):
        credentials = None
        try:
            if os.path.exists(GOOGLE_CREDENTIALS_PATH):
                scopes = ["https://www.googleapis.com/auth/generative-language",
                          "https://www.googleapis.com/auth/cloud-platform"]
                credentials = service_account.Credentials.from_service_account_file(GOOGLE_CREDENTIALS_PATH,
                                                                                    scopes=scopes)
            else:
                self.logger.warning("Google credentials file not found.")
        except:
            self.logger.warning("Error reading Google credentials file.")
        return credentials


    def config_log(self, user: Optional[str]):
        """
        Sets the current user for the current logger and the class name to print.
        :param user: the user
        """
        self.logger.set_user(user)


    def google_llm(self,
                   model_name: str,
                   context_window: int,
                   temperature: Optional[float] = None) -> GoogleGenAI:
        """Lazy initialization of the Google LLM."""
        self.logger.info(f"Initializing Google LLM with model: {model_name}")

        google_credentials = self.get_google_credentials()
        if not google_credentials:
            raise Exception("Google credentials file not found. Could not initialize Google llm")

        return GoogleGenAI(
            model=model_name,
            vertexai_config={"project": self.google_project_id,
                             "location": self.google_region_llm,
                             "credentials": google_credentials},
            temperature=temperature if temperature else 0.0,
            max_tokens=65535,
            context_window=context_window
        )


    def openai_llm(self, model_name: str) -> OpenAI:
        """Lazy initialization of the OpenAI LLM."""
        self.logger.info(f"Initializing OpenAI LLM with model: {model_name}")
        return OpenAI(model=model_name)


    def azure_llm(self,
                  model_name: str,
                  max_retries: int = None,
                  temperature: Optional[float] = None,
                  timeout: Optional[int] = None) -> AzureOpenAI:
        """Lazy initialization of the Azure OpenAI LLM."""
        self.logger.info(f"Initializing Azure OpenAI LLM with model: {model_name}")
        return AzureOpenAI(
            deployment_name=model_name,
            api_key=self.azure_llm_api_key,
            azure_endpoint=self.azure_endpoint,
            api_version=self.azure_llm_api_version,
            max_retries=max_retries if max_retries else 0,
            temperature=temperature if temperature else 1.0,
            timeout=timeout if timeout else 360,
        )


    @staticmethod
    def _openrouter_headers() -> Dict[str, str]:
        """Build the optional attribution headers recommended by OpenRouter."""
        config = settings.models_secrets.openrouter
        headers = {}
        if config.site_url:
            headers["HTTP-Referer"] = config.site_url
        if config.app_name:
            headers["X-Title"] = config.app_name
        return headers

    @staticmethod
    def _require_openrouter_api_key() -> str:
        config = settings.models_secrets.openrouter
        if not config.api_key:
            raise ValueError("OPENROUTER_API_KEY is required for OpenRouter models.")
        return config.api_key

    def openrouter_llm(
            self,
            model_name: str,
            context_window: Optional[int] = None,
            temperature: Optional[float] = None,
            max_tokens: Optional[int] = None,
            additional_kwargs: Optional[Dict[str, Any]] = None,
            max_retries: Optional[int] = None,
            timeout: Optional[int] = None,
    ) -> OpenRouterLLM:
        """Create an OpenRouter chat model through its OpenAI-compatible API."""
        api_key = self._require_openrouter_api_key()
        config = settings.models_secrets.openrouter
        self.logger.info(f"Initializing OpenRouter LLM with model: {model_name}")
        return OpenRouterLLM(
            model=model_name,
            api_key=api_key,
            api_base=config.api_base,
            temperature=temperature if temperature is not None else 0.0,
            max_tokens=max_tokens,
            additional_kwargs=additional_kwargs or {},
            context_window=context_window or 4096,
            max_retries=max_retries if max_retries is not None else 0,
            timeout=timeout if timeout is not None else 360,
            default_headers=self._openrouter_headers() or None,
        )

    def get_agent_vision_model(self) -> OpenRouterLLM:
        """Create the image-reading model using its dedicated settings."""
        config = settings.llm_vision
        if (config.provider or "").lower() != "openrouter":
            raise ValueError("The configured image-reading model must use OpenRouter.")

        model_name = config.model_name
        if model_name.startswith("openrouter:"):
            model_name = model_name.removeprefix("openrouter:")
        reasoning = config.get_reasoning_config()
        return self.openrouter_llm(
            model_name=model_name,
            context_window=config.context_window,
            temperature=config.temperature,
            max_tokens=config.max_tokens,
            additional_kwargs={"reasoning": reasoning} if reasoning else {},
        )

    def huggingface_llm(
            self,
            model_name: str,
            context_window: int,
            hf_token: Optional[str] = None,
            **kwargs,
    ) -> HuggingFaceLLM:
        """Lazy initialization of the Hugging Face LLM."""
        self.logger.info(f"Initializing HuggingFace LLM with model: {model_name}")
        token = hf_token or os.getenv("HF_TOKEN")

        model_kwargs = kwargs.pop("model_kwargs", {})
        tokenizer_kwargs = kwargs.pop("tokenizer_kwargs", {})

        if token:
            model_kwargs.setdefault("token", token)
            tokenizer_kwargs.setdefault("token", token)

        return HuggingFaceLLM(
            model_name=model_name,
            tokenizer_name=model_name,
            context_window=context_window,
            model_kwargs=model_kwargs,
            tokenizer_kwargs=tokenizer_kwargs,
            device_map=DEVICE,
            **kwargs,  # Keep any existing arguments (device_map, max_new_tokens, etc.)
        )


    def google_embedder(self, model_name: str) -> VertexTextEmbedding:
        if self._google_embed_model is None or self._google_embed_model.model_name != model_name:
            self.logger.info(f"Initializing Google Vertex AI embedding model: {model_name}")
            google_credentials = self.get_google_credentials()
            if not google_credentials:
                raise Exception("Google credentials file not found. Could not initialize Google llm")
            self._google_embed_model = VertexTextEmbedding(model_name=model_name,
                                                            project=self.google_project_id,
                                                           location=self.google_region_embedder,
                                                           credentials=google_credentials)
        return self._google_embed_model


    def openai_embedder(self, model_name: str) -> OpenAIEmbedding:
        if self._openai_embed_model is None or self._openai_embed_model.model_name != model_name:
            self.logger.info(f"Initializing OpenAI embedding model: {model_name}")
            self._openai_embed_model = OpenAIEmbedding(model=model_name)
        return self._openai_embed_model


    def openrouter_embedder(
            self,
            model_name: str,
            embedding_dimensions: Optional[int] = None,
    ) -> OpenAIEmbedding:
        """Create an OpenRouter embedding model through its OpenAI-compatible API."""
        api_key = self._require_openrouter_api_key()
        config = settings.models_secrets.openrouter
        cache_key = (model_name, embedding_dimensions)
        if self._openrouter_embed_key != cache_key:
            self.logger.info(f"Initializing OpenRouter embedding model: {model_name}")
            # LlamaIndex validates `model` against OpenAIEmbeddingModelType. Pass a
            # valid placeholder for that lookup and use `model_name` for the actual
            # model id sent to the OpenAI-compatible OpenRouter embeddings API.
            self._openrouter_embed_model = OpenAIEmbedding(
                model="text-embedding-3-small",
                model_name=model_name,
                api_key=api_key,
                api_base=config.api_base,
                dimensions=embedding_dimensions,
                default_headers=self._openrouter_headers() or None,
            )
            self._openrouter_embed_key = cache_key
        return self._openrouter_embed_model

    def azure_embedder(self, 
                       model_name: str, 
                       embedding_dimensions: int,
                       max_retries: int = None) -> AzureOpenAIEmbedding:
        if self._azureopenai_embed_model is None or self._azureopenai_embed_model.model_name != model_name:
            self.logger.info(f"Initializing Azure OpenAI embedding model: {model_name}")
            self._azureopenai_embed_model = AzureOpenAIEmbedding(
                deployment_name=model_name,
                api_key=self.azure_embedding_api_key,
                azure_endpoint=self.azure_endpoint,
                api_version=self.azure_embedding_api_version,
                max_retries=max_retries if max_retries else 0,
                dimensions=embedding_dimensions
            )
        return self._azureopenai_embed_model


    def huggingface_embedder(self, model_name: str) -> HuggingFaceEmbedding:
        if self._huggingface_embed_model is None or self._huggingface_embed_model.model_name != model_name:
            self.logger.info(f"Initializing Hugging Face embedding model: {model_name}")
            self._huggingface_embed_model = HuggingFaceEmbedding(model_name=model_name,
                                                                 normalize=True,
                                                                 device=DEVICE,
                                                                 trust_remote_code=True)
        return self._huggingface_embed_model


    def get_model_from_config(
        self,
        model_config: Union[LLMConfig, EmbedderConfig],
        **kwargs,
    ) -> ModelType:
        """Create a model directly from a pipeline-specific typed config."""
        provider = model_config.provider
        model_name = model_config.model_name
        if ":" in model_name:
            model_provider, model_name = model_name.split(":", 1)
            if provider and provider.lower() != model_provider.lower():
                raise ValueError(
                    f"Model provider '{model_provider}' does not match configured provider '{provider}'."
                )
            provider = provider or model_provider
        if not provider:
            raise ValueError(f"No provider configured for model '{model_name}'.")

        if isinstance(model_config, EmbedderConfig):
            return self._create_embedder(
                provider=provider,
                actual_name=model_name,
                config={"embedding_dimensions": model_config.embedding_dimensions},
                **kwargs,
            )

        reasoning = model_config.get_reasoning_config()
        return self._create_llm(
            provider=provider,
            actual_name=model_name,
            config={"context_window": model_config.context_window},
            temperature=model_config.temperature,
            max_tokens=model_config.max_tokens,
            additional_kwargs={"reasoning": reasoning} if reasoning else {},
            **kwargs,
        )


    def _create_llm(self, provider: str, actual_name: str, config: Dict, **kwargs) -> ModelType:
        """Handles the instantiation logic for LLMs."""
        context_window = config.get("context_window")
        temperature = kwargs.get("temperature")

        if provider == "google":
            return self.google_llm(
                model_name=actual_name,
                context_window=context_window,
                temperature=temperature
            )

        elif provider == "openai":
            return self.openai_llm(actual_name)

        elif provider == "openrouter":
            return self.openrouter_llm(
                model_name=actual_name,
                context_window=context_window,
                temperature=temperature,
                max_tokens=kwargs.get("max_tokens"),
                additional_kwargs=kwargs.get("additional_kwargs"),
                max_retries=kwargs.get("max_retries"),
                timeout=kwargs.get("timeout"),
            )

        elif provider == "azure":
            return self.azure_llm(
                model_name=actual_name,
                temperature=temperature,
                max_retries=kwargs.get("max_retries"),
                timeout=kwargs.get("timeout")
            )

        elif provider == "huggingface":
            return self.huggingface_llm(actual_name, context_window)

        else:
            raise ValueError(f"Unsupported LLM provider: {provider}")


    def _create_embedder(self, provider: str, actual_name: str, config: Dict, **kwargs) -> ModelType:
        """Handles the instantiation logic for Embedders."""
        if provider == "google":
            return self.google_embedder(actual_name)

        elif provider == "openai":
            return self.openai_embedder(actual_name)

        elif provider == "openrouter":
            return self.openrouter_embedder(
                model_name=actual_name,
                embedding_dimensions=config.get("embedding_dimensions"),
            )

        elif provider == "azure":
            return self.azure_embedder(
                model_name=actual_name,
                embedding_dimensions=config["embedding_dimensions"],
                max_retries=kwargs.get("max_retries")
            )

        elif provider == "huggingface":
            return self.huggingface_embedder(actual_name)

        else:
            raise ValueError(f"Unsupported Embedder provider: {provider}")