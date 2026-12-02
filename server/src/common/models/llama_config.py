from llama_index.core import Settings

from src.common.models.manager import ModelManager
from src.common.logging.logger import DebugLogger
from config.settings import SettingsManager

conf_settings = SettingsManager.get_instance().get_settings()

class \
        LIConfig:
    def __init__(self):
        """
        Initializes the LlamaIndexConfigurator by setting up embedding and LLM models
        from environment variables and logging the configuration.
        """
        self.logger = DebugLogger(class_name=self.__class__.__name__, main_feature="SYSTEM")
        self.logger.info("Setting llama index up...")
        self.model_manager = ModelManager()

        self.llm_name = conf_settings.llm_synthesis
        self.embed_model_name = conf_settings.embedder

        # Validate and configure
        self._validate_env_vars()
        self._configure_settings()

        self.logger.success("LlamaIndex is ready.")

    def _validate_env_vars(self) -> None:
        """
        Validates that the required environment variables are set.
        """
        missing_vars = []
        if not self.embed_model_name:
            missing_vars.append("embedder")

        if missing_vars:
            raise EnvironmentError(
                f"The following model settings are not configured: {', '.join(missing_vars)}"
            )

    def _configure_settings(self) -> None:
        """
        Configures the LlamaIndex settings for embedding and LLM models.
        """
        try:
            Settings.llm = self.model_manager.get_model_from_config(self.llm_name)
            Settings.embed_model = self.model_manager.get_model_from_config(self.embed_model_name)

            # Log configuration details
            self.logger.info(f"Configured LLM provider as '{self.llm_name.provider}'")
            self.logger.info(
                f"Configured query embedding provider as '{self.embed_model_name.provider}'"
            )
        except Exception as e:
            self.logger.error("Error configuring LlamaIndex settings", exc_info=True)
            raise