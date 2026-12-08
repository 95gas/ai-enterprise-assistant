import logging
import os
import sys
from datetime import datetime, timedelta
from multiprocessing import cpu_count
from pathlib import Path
from threading import Lock
from typing import Any, ClassVar, Literal, Optional
from urllib.parse import unquote, urlsplit

import yaml
from dotenv import load_dotenv
from pydantic import (
    AliasChoices,
    BaseModel,
    Field,
    computed_field,
    model_validator,
)
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
)


def disable_external_loggers():
    """Disable noisy third-party loggers without hiding startup errors."""
    logging.getLogger("neo4j.notifications").disabled = True
    logging.getLogger("werkzeug").disabled = True
    logging.getLogger("httpx").disabled = True


disable_external_loggers()

CONFIG_DIR = Path(__file__).resolve().parent
REPOSITORY_ROOT = CONFIG_DIR.parent
SECRETS_ENV = CONFIG_DIR / "secrets.env"

# Populate os.environ from secrets.env without overriding explicit environment variables
# (so Docker Compose environment overrides always win).
load_dotenv(SECRETS_ENV, override=False)

ENV_FILES = (SECRETS_ENV,)
GENERAL_CONFIGS = ("system.yaml", "models.yaml", "users.yaml")
SERVICE_CONFIG_ROOT = CONFIG_DIR / "services"
SERVICE_CONFIG_ALIASES = {}


def _service_config_dir(service_name: str) -> Path:
    """Resolve a service config from an assembled image or the repository tree."""
    candidates = (
        SERVICE_CONFIG_ROOT / service_name,
        REPOSITORY_ROOT / "services" / service_name / "config",
    )
    return next((path for path in candidates if path.is_dir()), candidates[0])


ACTIVE_SERVICE = os.getenv("ASKME_SERVICE", "").strip()
SERVICE_CONFIG_DIR = (
    _service_config_dir(ACTIVE_SERVICE) if ACTIVE_SERVICE else CONFIG_DIR
)


def _active_service_config_dirs() -> list[Path]:
    configured = os.getenv("ASKME_CONFIG_SERVICES")
    if configured is not None:
        names = [name.strip() for name in configured.split(",") if name.strip()]
    elif ACTIVE_SERVICE:
        names = list(
            SERVICE_CONFIG_ALIASES.get(ACTIVE_SERVICE, (ACTIVE_SERVICE,))
        )
    else:
        # Tests and one-off tools without a service context retain the full config.
        names = sorted(
            path.name
            for path in (REPOSITORY_ROOT / "services").iterdir()
            if path.is_dir() and (path / "config").is_dir()
        )
    return [_service_config_dir(name) for name in names]


def _get_chat_skill_registry():
    """Import chat skills from either the assembled image or service source tree."""
    try:
        from src.features.rag.chat.agents.skills.registry import SkillRegistry

        return SkillRegistry
    except ModuleNotFoundError:
        chat_source = REPOSITORY_ROOT / "services" / "chat-service" / "src"
        if chat_source.is_dir():
            source_path = str(chat_source)
            if source_path not in sys.path:
                sys.path.insert(0, source_path)
            from agents.skills.registry import SkillRegistry

            return SkillRegistry
        raise

logger = logging.getLogger(__name__)


# --- System ---
class EmbedderConfig(BaseModel):
    model_name: str
    provider: str
    embedding_dimensions: int = Field(gt=0)


class DefaultUserValues(BaseModel):
    tot_token_limit: int = 1000000
    expiring_date_trial: str = Field(
        default_factory=lambda: (datetime.now() + timedelta(days=30)).strftime(
            "%Y/%m/%d %H:%M:%S"
        )
    )
    tot_limit_reset_period: str = "day"


class UserGroupConfig(BaseModel):
    mode: Literal["extend", "substitute"]
    groups: list[str]


class UserPermissionsConfig(BaseModel):
    include: list[str] = Field(
        description="Can contain user emails or groups, that have access to the feature."
    )
    exclude: list[str] = Field(
        description="Can contain user emails or groups, that don't have access to the feature."
    )


class CredentialsSettings(BaseModel):
    token_limit_enabled: bool = True
    default_values: DefaultUserValues = Field(default_factory=DefaultUserValues)
    groups: dict[str, UserGroupConfig] = Field(default_factory=dict)
    permissions: dict[str, UserPermissionsConfig] = Field(default_factory=dict)


class SystemSettings(BaseSettings):
    model_config = SettingsConfigDict(
        extra="ignore", case_sensitive=True, populate_by_name=True, env_file=ENV_FILES
    )

    port: int | None = Field(
        8080, validation_alias=AliasChoices("PORT", "SERVER_PORT")
    )
    num_workers: int | None = Field(
        max(1, min((cpu_count() or 1) - 1, 5)), validation_alias="NUM_WORKERS"
    )
    device: Literal["cpu", "cuda"] | None = Field("cpu", validation_alias="DEVICE")
    allowed_origins: list[str] = Field(default_factory=list)
    enable_google_workspace: bool = Field(
        False, validation_alias="ENABLE_GOOGLE_WORKSPACE"
    )

    @model_validator(mode="before")
    @classmethod
    def calculate_system_defaults(cls, data: Any) -> Any:
        """Calculate system defaults from the provided settings."""
        if isinstance(data, dict):
            origins_list = data.get("ALLOWED_ORIGINS_LIST")
            if origins_list and isinstance(origins_list, str):
                data["allowed_origins"] = [x.strip() for x in origins_list.split(",")]
            elif "allowed_origins" not in data:
                port = data.get("PORT", data.get("SERVER_PORT", data.get("port", 8080)))
                data["allowed_origins"] = [f"http://localhost:{port}"]
        return data


# --- Databases ---
class S3Settings(BaseSettings):
    model_config = SettingsConfigDict(
        extra="ignore",
        case_sensitive=True,
        env_file=ENV_FILES,
    )

    url: str = Field("http://localhost:8333", validation_alias="S3_URL")
    username: str = Field(
        "ask-local-s3",
        validation_alias=AliasChoices("S3_ACCESS_KEY", "S3_USERNAME"),
    )
    password: str = Field(
        "ask-local-s3-secret",
        validation_alias=AliasChoices("S3_SECRET_KEY", "S3_PASSWORD"),
    )
    shared_structure: list[str] = Field(default_factory=lambda: ["common"])


class PostgresSettings(BaseSettings):
    model_config = SettingsConfigDict(
        extra="ignore",
        case_sensitive=True,
        env_file=ENV_FILES,
    )

    database_url: str | None = Field(None, validation_alias="DATABASE_URL")
    host: str = Field("localhost", validation_alias="POSTGRES_HOST")
    port: int = Field(5432, validation_alias="POSTGRES_PORT")
    database: str = Field("ask", validation_alias="POSTGRES_DB")
    username: str = Field("ask", validation_alias="POSTGRES_USER")
    password: str = Field("ask", validation_alias="POSTGRES_PASSWORD")

    @model_validator(mode="before")
    @classmethod
    def prefer_postgres_components(cls, data: Any) -> Any:
        """Select the PostgreSQL components enabled by the settings."""
        if not isinstance(data, dict):
            return data
        component_fields = (
            "host",
            "port",
            "database",
            "username",
            "password",
            "POSTGRES_HOST",
            "POSTGRES_PORT",
            "POSTGRES_DB",
            "POSTGRES_USER",
            "POSTGRES_PASSWORD",
        )
        if any(field in data for field in component_fields):
            data.pop("database_url", None)
            data.pop("DATABASE_URL", None)
        return data

    @property
    def url(self) -> str:
        """Build the configured database connection URL."""
        if self.database_url:
            return self.database_url
        from sqlalchemy.engine import URL

        return URL.create(
            "postgresql+psycopg",
            username=self.username,
            password=self.password,
            host=self.host,
            port=self.port,
            database=self.database,
        ).render_as_string(hide_password=False)


class Neo4jSettings(BaseSettings):
    model_config = SettingsConfigDict(
        extra="ignore", case_sensitive=True, env_file=ENV_FILES
    )
    url: str | None = Field("bolt://localhost:7687", validation_alias="NEO4J_URL")
    username: str | None = Field(None, validation_alias="NEO4J_USERNAME")
    password: str | None = Field(None, validation_alias="NEO4J_PASSWORD")
    database: str | None = Field(None, validation_alias="NEO4J_DATABASE")


class RedisSettings(BaseSettings):
    model_config = SettingsConfigDict(
        extra="ignore", case_sensitive=True, env_file=ENV_FILES
    )
    host: str = Field("localhost", validation_alias="REDIS_HOST")
    port: int = Field(6379, validation_alias="REDIS_PORT")
    password: str | None = Field(None, validation_alias="REDIS_PASSWORD")
    db: int = Field(0, validation_alias="REDIS_DB")
    url: str | None = Field(None, validation_alias="REDIS_URL")


# --- Connectors ---
class Connectors(BaseSettings):
    model_config = SettingsConfigDict(
        extra="ignore", case_sensitive=True, env_file=ENV_FILES
    )
    sharepoint_tenant_id: str | None = Field(
        None,
        description="The ID of your tenant (e.g. 'mycompanyname')",
        validation_alias="SHAREPOINT_TENANT_ID",
    )
    sharepoint_client_id: str | None = Field(
        None,
        description="The unique client identifier (also known as Application ID) used for authenticating requests to the SharePoint API.",
        validation_alias="SHAREPOINT_CLIENT_ID",
    )
    sharepoint_client_secret: str | None = Field(
        None,
        description="The client secret or password associated with the client application.",
        validation_alias="SHAREPOINT_CLIENT_SECRET",
    )


# --- Microservices ---
class MicroservicesSettings(BaseSettings):
    model_config = SettingsConfigDict(
        extra="ignore", case_sensitive=True, env_file=ENV_FILES
    )
    secret: str | None = Field(
        "dev-microservices-secret",
        description="The secret to authenticate requests between microservices.'",
        validation_alias="SECRET",
    )
    task_ttl: int = Field(86400, description="Time-to-live for tasks in seconds.")


# --- Auth and Security ---
class JWTSettings(BaseSettings):
    model_config = SettingsConfigDict(
        extra="ignore", case_sensitive=True, env_file=ENV_FILES
    )
    algorithm: str = Field("HS256", validation_alias="JWT_ALGORITHM")
    expire_minutes: int = Field(5, validation_alias="JWT_EXPIRE_MINUTES")
    secret: str | None = Field(None, validation_alias="JWT_SECRET")


# --- Models ---
class AzureSettings(BaseSettings):
    model_config = SettingsConfigDict(
        extra="ignore", case_sensitive=True, env_file=ENV_FILES
    )
    endpoint: str | None = Field(
        None,
        description="The base URL for your Azure OpenAI resource (e.g. 'https://res-name.openai.azure.com/').",
        validation_alias="AZURE_ENDPOINT",
    )
    deployment_name: str | None = Field(
        None,
        description="The custom name assigned to your model deployment (e.g. 'gpt-4-model').",
        validation_alias="AZURE_DEPLOYMENT_NAME",
    )
    llm_api_version: str | None = Field(
        None,
        description="The API version for chat completions (e.g. '2024-02-15-preview').",
        validation_alias="AZURE_CHAT_API_VERSION",
    )
    llm_api_key: str | None = Field(
        None,
        description="The secret API key for your Azure OpenAI resource.",
        validation_alias="AZURE_CHAT_API_KEY",
    )
    embedder_api_version: str | None = Field(
        None,
        description="The API version for the embedding model (e.g. '2023-05-15').",
        validation_alias="AZURE_EMBEDDING_API_VERSION",
    )
    embedder_api_key: str | None = Field(
        None,
        description="The secret API key for your Azure Embedding resource.",
        validation_alias="AZURE_EMBEDDING_API_KEY",
    )


class GoogleSettings(BaseSettings):
    model_config = SettingsConfigDict(
        extra="ignore", case_sensitive=True, env_file=ENV_FILES
    )
    project_id: str | None = Field(
        None,
        description="The GCP Project ID (e.g. 'my-awesome-ai-project').",
        validation_alias="GOOGLE_PROJECT_ID",
    )
    region_llm: str | None = Field(
        None,
        description="The GCP region for LLM services (e.g. 'us-east4').",
        validation_alias="GOOGLE_REGION_LLM",
    )
    region_embedder: str | None = Field(
        None,
        description="The GCP region for embedding services (e.g. 'us-central1').",
        validation_alias="GOOGLE_REGION_EMBEDDER",
    )


class OpenAISettings(BaseSettings):
    model_config = SettingsConfigDict(
        extra="ignore", case_sensitive=True, env_file=ENV_FILES
    )
    api_key: str | None = Field(
        None,
        description="The standard OpenAI API secret key (e.g. 'sk-proj-xyz...').",
        validation_alias="OPENAI_API_KEY",
    )


class OpenRouterSettings(BaseSettings):
    model_config = SettingsConfigDict(
        extra="ignore",
        case_sensitive=True,
        env_file=ENV_FILES,
    )
    api_key: str | None = Field(None, validation_alias="OPENROUTER_API_KEY")
    api_base: str = Field(
        "https://openrouter.ai/api/v1",
        validation_alias="OPENROUTER_API_BASE",
    )
    site_url: str | None = Field(None, validation_alias="OPENROUTER_SITE_URL")
    app_name: str | None = Field(None, validation_alias="OPENROUTER_APP_NAME")


ReasoningEffort = Literal["none", "minimal", "low", "medium", "high", "xhigh", "max"]


class LLMConfig(BaseModel):
    skill: str | None = Field(
        default=None,
        description="Skill directory name under agents/skills/ (e.g. 'intent-router').",
    )
    model_name: str = Field(
        default="openrouter:openrouter/free",
        description=(
            "PydanticAI model identifier (e.g. 'openrouter:openrouter/free' or "
            "'openrouter:nvidia/nemotron-3-nano-30b-a3b:free')."
        ),
    )
    temperature: float = Field(default=0.2, ge=0.0, le=2.0)
    max_tokens: int = Field(default=2048, gt=0)
    provider: str | None = None
    context_window: int | None = Field(default=None, gt=0)
    base_url: str | None = None
    device: str | None = None
    torch_dtype: str | None = None
    load_in_4bit: bool = False
    reasoning_enabled: bool | None = Field(
        default=None,
        description="Enable or disable reasoning/thinking tokens (e.g. on OpenRouter models).",
    )
    reasoning_effort: ReasoningEffort | None = Field(
        default=None,
        description="OpenRouter/OpenAI-style reasoning effort level.",
    )
    reasoning_max_tokens: int | None = Field(
        default=None,
        gt=0,
        description="Optional reasoning token budget; cannot be combined with reasoning_effort.",
    )
    reasoning_exclude: bool | None = Field(
        default=None,
        description="Exclude reasoning text from the response when supported by the provider.",
    )
    system_prompt: str = Field(
        default="You are a helpful assistant.",
        description="System prompt for this LLM configuration.",
    )
    user_prompt: str = Field(
        default="{query}",
        description="User prompt template for this LLM configuration.",
    )
    examples: str = Field(
        default="",
        description="Optional few-shot examples appended to the system prompt.",
    )

    @model_validator(mode="after")
    def validate_reasoning_options(self) -> "LLMConfig":
        """Validate reasoning options."""
        if self.reasoning_max_tokens is not None and self.reasoning_effort is not None:
            raise ValueError(
                "reasoning_max_tokens cannot be combined with reasoning_effort."
            )
        if self.skill is not None:
            SkillRegistry = _get_chat_skill_registry()
            loaded = SkillRegistry.get(self.skill)
            self.system_prompt = loaded.system_prompt
            if loaded.examples and not self.examples:
                self.examples = loaded.examples
        return self

    def get_reasoning_config(self) -> dict[str, Any] | None:
        """Return provider-compatible reasoning options when configured."""
        reasoning: dict[str, Any] = {}
        if self.reasoning_enabled is False:
            reasoning["enabled"] = False
        elif self.reasoning_max_tokens is not None:
            reasoning["max_tokens"] = self.reasoning_max_tokens
        elif self.reasoning_effort is not None:
            reasoning["effort"] = self.reasoning_effort
        elif self.reasoning_enabled is not None:
            reasoning["enabled"] = self.reasoning_enabled

        if self.reasoning_exclude is not None:
            reasoning["exclude"] = self.reasoning_exclude
        return reasoning or None


class ChatModelOption(BaseModel):
    """A user-selectable OpenRouter model for final chat responses."""

    id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    description: str = ""
    context_window: int | None = Field(default=None, gt=0)


class GuardrailLLMConfig(LLMConfig):
    provider: str
    api_key_env_var: str


class GuardrailConfig(BaseModel):
    llm: GuardrailLLMConfig
    rails: dict[str, Any]


AgentLLMSettings = LLMConfig


class HuggingFaceSettings(BaseSettings):
    model_config = SettingsConfigDict(
        extra="ignore", case_sensitive=True, env_file=ENV_FILES
    )
    api_token: str | None = Field(
        None,
        description="The Hugging Face Hub User Access Token.",
        validation_alias=AliasChoices(
            "HUGGINGFACE_API_TOKEN", "HUGGINGFACEHUB_API_TOKEN"
        ),
    )


class ModelsSettings(BaseSettings):
    azure: AzureSettings | None = Field(default_factory=AzureSettings)
    google: GoogleSettings | None = Field(default_factory=GoogleSettings)
    openai: OpenAISettings | None = Field(default_factory=OpenAISettings)
    openrouter: OpenRouterSettings | None = Field(default_factory=OpenRouterSettings)
    huggingface: HuggingFaceSettings | None = Field(
        default_factory=HuggingFaceSettings
    )


class YamlConfigSource(PydanticBaseSettingsSource):
    """Loads top-level Settings values from focused YAML pipeline files."""

    def get_field_value(self, field: Any, field_name: str) -> tuple[Any, str, bool]:
        """Retrieve a field value from the configuration source."""
        return None, field_name, False

    @staticmethod
    def _merge(target: dict[str, Any], source: dict[str, Any]) -> None:
        """Merge values from the source configuration into the target."""
        for key, value in source.items():
            if isinstance(value, dict) and isinstance(target.get(key), dict):
                YamlConfigSource._merge(target[key], value)
            else:
                target[key] = value

    def __call__(self) -> dict[str, Any]:
        """Load and return settings from the configured sources."""
        data: dict[str, Any] = {}
        paths = [CONFIG_DIR / filename for filename in GENERAL_CONFIGS]
        for service_config_dir in _active_service_config_dirs():
            paths.extend(sorted(service_config_dir.glob("*.yaml")))
        for path in paths:
            if not path.exists():
                continue
            try:
                content = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            except yaml.YAMLError as exc:
                raise ValueError(
                    f"Invalid YAML configuration in {path}: {exc}"
                ) from exc
            if not isinstance(content, dict):
                raise ValueError(
                    f"Configuration file {path} must contain a YAML mapping."
                )
            self._merge(data, content)
        return data


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        extra="ignore", case_sensitive=True, populate_by_name=True, env_file=ENV_FILES
    )

    theme: str = Field("askme", validation_alias="THEME")

    system: SystemSettings = Field(default_factory=SystemSettings)
    postgres: PostgresSettings = Field(default_factory=PostgresSettings)
    neo4j: Neo4jSettings = Field(default_factory=Neo4jSettings)
    redis: RedisSettings = Field(default_factory=RedisSettings)
    jwt: JWTSettings = Field(default_factory=JWTSettings)
    s3: S3Settings = Field(default_factory=S3Settings)

    connectors: Connectors = Field(default_factory=Connectors)

    microservices: MicroservicesSettings = Field(default_factory=MicroservicesSettings)
    models_secrets: ModelsSettings = Field(default_factory=ModelsSettings)
    CHAT_HISTORY_BUFFER_SIZE: int = 8192
    WEB_SEARCH_TOP_PAGES: int = Field(default=3, ge=1, le=10)
    SEARXNG_URL: str = "http://localhost:8088"
    # New strict routing contract: the router only returns self-contained tasks and
    # can only select the specialists that are available for the current turn.
    STRICT_ROUTER_ENABLED: bool = True
    # Skip the intermediate evidence-summary LLM call when the retrieved text is
    # small enough for the answer synthesizer to consume directly.
    SEARCH_SUMMARY_MAX_CHARS: int = 12000
    # Optional retrieval reranking. Empty mode disables it. Supported modes are
    # the ones accepted by Reranker.run (semantic_rerank, rankgpt, google, cohere,
    # sentence_transformer).
    RERANKER_MODE: str = ""
    RERANKER_TOP_N: int = 10
    RERANKER_MIN_SCORE_RATIO: float = Field(default=0.5, ge=0.0, le=1.0)
    CHAT_ATTACHMENT_MAX_FILES: int = Field(default=5, ge=1, le=10)
    CHAT_ATTACHMENT_MAX_FILE_BYTES: int = Field(default=10_000_000, ge=1)
    CHAT_ATTACHMENT_MAX_TOTAL_BYTES: int = Field(default=20_000_000, ge=1)
    CHAT_ATTACHMENT_MAX_PDF_PAGES: int = Field(default=20, ge=1, le=100)
    CHUNK_SIZE: int = 256
    CHUNK_OVERLAP: int = 0
    DATE_FORMAT: str = "%Y/%m/%d %H:%M:%S"
    MAX_PRIVATE_DOCS_PER_USER: int = 10
    storage_path: Path | None = Field(None, validation_alias="STORAGE_PATH")

    # --- Typed YAML configuration ---
    credentials: CredentialsSettings = Field(default_factory=CredentialsSettings)

    llm_chat_name: LLMConfig = Field(default_factory=LLMConfig)
    guardrail: GuardrailConfig | None = None
    llm_doc: LLMConfig = Field(default_factory=LLMConfig)
    embedder: EmbedderConfig = Field(
        default_factory=lambda: EmbedderConfig(
            model_name="openrouter/free",
            provider="openrouter",
            embedding_dimensions=4096,
        )
    )
    llm_query_rewrite: LLMConfig = Field(default_factory=LLMConfig)
    llm_intent: LLMConfig = Field(default_factory=LLMConfig)
    llm_searchweb: LLMConfig = Field(default_factory=LLMConfig)
    llm_searchdocs: LLMConfig = Field(default_factory=LLMConfig)
    llm_readfiles: LLMConfig = Field(default_factory=LLMConfig)
    llm_vision: LLMConfig = Field(default_factory=LLMConfig)
    llm_markdown: LLMConfig = Field(default_factory=LLMConfig)
    llm_code: LLMConfig = Field(default_factory=LLMConfig)
    llm_synthesis: LLMConfig = Field(default_factory=LLMConfig)
    llm_workspace: LLMConfig = Field(default_factory=LLMConfig)
    llm_filesystem: LLMConfig = Field(default_factory=LLMConfig)
    chat_models: list[ChatModelOption] = Field(default_factory=list)

    @computed_field
    def STORAGE_PATH(self) -> Path:
        """Return the configured storage directory."""
        configured_path = os.getenv("STORAGE_PATH")
        if configured_path:
            return Path(configured_path)
        if self.storage_path:
            return self.storage_path
        return Path.home() / "ask_storage" / "docs"

    @computed_field
    def STORAGE_TEMP_DOCS(self) -> Path:
        """Return the temporary-document storage directory."""
        return self.STORAGE_PATH.parent / "temp"

    @computed_field
    def STORAGE_FAILED_DOCS(self) -> Path:
        """Return the failed-document storage directory."""
        return self.STORAGE_PATH.parent / "failed"

    @computed_field
    def STORAGE_MARKDOWN(self) -> Path:
        """Return the Markdown storage directory."""
        return self.STORAGE_PATH.parent / "markdowns"

    @computed_field
    def STORAGE_CHATS(self) -> Path:
        """Return the chat storage directory."""
        return self.STORAGE_PATH.parent / "chats"

    @computed_field
    def STORAGE_WIKI(self) -> Path:
        """Return the wiki storage directory."""
        return self.STORAGE_PATH.parent / "wiki"

    @computed_field
    def SECRET_KEY_PATH(self) -> Path:
        """Return the path to the application secret key."""
        return CONFIG_DIR / "secret_key.txt"

    @computed_field
    def GOOGLE_CREDENTIALS_PATH(self) -> Path:
        """Return the path to the Google credentials file."""
        configured_path = os.getenv("GOOGLE_CREDENTIALS_PATH")
        return (
            Path(configured_path)
            if configured_path
            else CONFIG_DIR / "google_credentials.json"
        )

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        """Configure the sources used to load application settings."""
        return (
            init_settings,  # 1. Arguments passed to constructor
            env_settings,  # 2. Environment Variables
            dotenv_settings,  # 3. .env files
            YamlConfigSource(settings_cls),
        )


class SettingsManager:
    """Thread-safe singleton that loads and provides application settings once."""

    _instance: ClassVar[Optional["SettingsManager"]] = None
    _settings: ClassVar[Settings | None] = None
    _lock: ClassVar[Lock] = Lock()

    def __new__(cls) -> "SettingsManager":
        """Create or return the SettingsManager instance."""
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = super().__new__(cls)
        return cls._instance

    @classmethod
    def get_instance(cls) -> "SettingsManager":
        """Return instance."""
        return cls()

    def get_settings(self) -> Settings:
        """Return settings."""
        cls = type(self)
        if cls._settings is None:
            with cls._lock:
                if cls._settings is None:
                    try:
                        settings = Settings()
                        _validate_production_settings(settings)
                        cls._settings = settings
                    except Exception:
                        logger.exception("Failed to load configuration")
                        raise
                    logger.info(
                        f"Loaded configuration for Theme: {cls._settings.theme}"
                    )
                    logger.info(
                        "Active Port: %s | Workers: %s",
                        cls._settings.system.port,
                        cls._settings.system.num_workers,
                    )
        settings = cls._settings
        assert settings is not None
        return settings


def _validate_production_settings(settings: Settings) -> None:
    """Fail closed when production is configured with known demo credentials."""
    if os.getenv("APP_ENV", "").strip().lower() not in {"production", "prod"}:
        return

    required = {
        "JWT_SECRET": os.getenv("JWT_SECRET", ""),
        "SECRET": os.getenv("SECRET", ""),
    }
    if ACTIVE_SERVICE == "chat-service":
        required["HITL_REDIS_URL"] = os.getenv("HITL_REDIS_URL", "")
    if ACTIVE_SERVICE == "evaluation":
        required["EVALUATION_API_KEY"] = os.getenv("EVALUATION_API_KEY", "")
    if ACTIVE_SERVICE in {"md-maker", "md-ingestor", "temporal-worker"}:
        required["TEMPORAL_ACTIVITY_JWT_SECRET"] = os.getenv(
            "TEMPORAL_ACTIVITY_JWT_SECRET", ""
        )

    placeholders = {
        "demo",
        "password",
        "neo4jdemo",
        "ask-local-demo-jwt-secret-change-before-deployment",
        "ask-local-demo-microservices-secret",
        "ask-local-demo-searxng-secret-change-before-deployment",
        "dev-microservices-secret",
    }
    for name, value in required.items():
        if len(value) < 32 or value.strip().lower() in placeholders:
            raise ValueError(
                f"{name} must be set to a unique high-entropy production secret."
            )

    for name, value in os.environ.items():
        normalized_name = name.upper()
        if (
            any(part in normalized_name for part in ("PASSWORD", "SECRET", "TOKEN", "API_KEY"))
            and value.strip().lower() in placeholders
        ):
            raise ValueError(
                f"{name} contains a known demo credential; refuse production startup."
            )

    database_url = os.getenv("DATABASE_URL", "")
    if database_url:
        embedded_password = unquote(urlsplit(database_url).password or "").strip().lower()
        if embedded_password in placeholders:
            raise ValueError(
                "DATABASE_URL contains a known demo password; refuse production startup."
            )
