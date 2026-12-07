"""PydanticAI model and message helpers for multi-provider LLM execution."""

from __future__ import annotations

import os
import inspect
from typing import Any, List, Optional, Sequence

from pydantic_ai.messages import (
    ImageUrl,
    ModelMessage,
    ModelRequest,
    ModelResponse,
    TextPart,
    UserPromptPart,
)
from pydantic_ai import Agent
from pydantic_ai.models import Model

try:
    from openai import AsyncOpenAI
    from pydantic_ai.models.google import GoogleModel
    from pydantic_ai.models.openai import OpenAIChatModel
    from pydantic_ai.providers.google import GoogleProvider
    from pydantic_ai.providers.openai import OpenAIProvider

    _PAI_V2 = True
except ImportError:  # Pydantic AI 0.x compatibility for the legacy server/Marker image.
    from openai import APIStatusError, NOT_GIVEN
    from pydantic_ai.exceptions import ModelHTTPError
    from pydantic_ai.models.openai import OpenAIModel as OpenAIChatModel

    _PAI_V2 = False

from config.settings import SettingsManager

settings = SettingsManager.get_instance().get_settings()


if _PAI_V2:

    class OpenRouterPydanticAIModel(OpenAIChatModel):
        """OpenAI-compatible chat model configured for OpenRouter."""

        def __init__(
            self,
            model_name: str,
            *,
            default_headers: Optional[dict[str, str]] = None,
            **kwargs: Any,
        ) -> None:
            api_key = kwargs.pop("api_key", None)
            base_url = kwargs.pop("base_url", None)
            client = kwargs.pop("openai_client", None) or AsyncOpenAI(
                api_key=api_key,
                base_url=base_url,
                default_headers=default_headers,
            )
            provider = kwargs.pop("provider", None) or OpenAIProvider(
                openai_client=client
            )
            object.__setattr__(self, "_openrouter_default_headers", default_headers)
            super().__init__(model_name, provider=provider, **kwargs)

        @property
        def default_headers(self) -> Optional[dict[str, str]]:
            return self._openrouter_default_headers

else:

    class OpenRouterPydanticAIModel(OpenAIChatModel):
        """Legacy OpenAI-compatible model that forwards OpenRouter's reasoning body."""

        default_headers: Optional[dict[str, str]] = None

        def __init__(
            self,
            model_name: str,
            *,
            default_headers: Optional[dict[str, str]] = None,
            **kwargs: Any,
        ) -> None:
            super().__init__(model_name, **kwargs)
            object.__setattr__(self, "default_headers", default_headers)

        async def _completions_create(
            self, messages, stream, model_settings, model_request_parameters
        ):
            """Create a completion through the legacy OpenAI-compatible client."""
            tools = self._get_tools(model_request_parameters)
            tool_choice = (
                None
                if not tools
                else "required"
                if not model_request_parameters.allow_text_result
                else "auto"
            )
            openai_messages = []
            for message in messages:
                async for mapped_message in self._map_message(message):
                    openai_messages.append(mapped_message)

            try:
                return await self.client.chat.completions.create(
                    model=self.model_name,
                    messages=openai_messages,
                    n=1,
                    parallel_tool_calls=model_settings.get(
                        "parallel_tool_calls", NOT_GIVEN
                    ),
                    tools=tools or NOT_GIVEN,
                    tool_choice=tool_choice or NOT_GIVEN,
                    stream=stream,
                    stream_options={"include_usage": True} if stream else NOT_GIVEN,
                    max_tokens=model_settings.get("max_tokens", NOT_GIVEN),
                    temperature=model_settings.get("temperature", NOT_GIVEN),
                    top_p=model_settings.get("top_p", NOT_GIVEN),
                    timeout=model_settings.get("timeout", NOT_GIVEN),
                    seed=model_settings.get("seed", NOT_GIVEN),
                    presence_penalty=model_settings.get("presence_penalty", NOT_GIVEN),
                    frequency_penalty=model_settings.get("frequency_penalty", NOT_GIVEN),
                    logit_bias=model_settings.get("logit_bias", NOT_GIVEN),
                    reasoning_effort=model_settings.get(
                        "openai_reasoning_effort", NOT_GIVEN
                    ),
                    extra_body=model_settings.get("extra_body") or {},
                    extra_headers=self.default_headers or NOT_GIVEN,
                )
            except APIStatusError as exc:
                if exc.status_code >= 400:
                    raise ModelHTTPError(
                        status_code=exc.status_code,
                        model_name=self.model_name,
                        body=exc.body,
                    ) from exc
                raise


def get_model_name(llm: Any) -> str:
    """Extract a human-readable model name from a PydanticAI model."""
    if llm is None:
        return "unknown"
    for attr in ("model_name", "model", "name"):
        val = getattr(llm, attr, None)
        if isinstance(val, str) and val:
            return val
    metadata = getattr(llm, "metadata", None)
    if metadata is not None and getattr(metadata, "model_name", None):
        return str(metadata.model_name)
    return llm.__class__.__name__


def agent_output_option(output_type: Any) -> dict[str, Any]:
    """Return the structured-output keyword accepted by the installed Pydantic AI version."""
    parameter = "output_type" if "output_type" in inspect.signature(Agent).parameters else "result_type"
    return {parameter: output_type}


def get_agent_output(result: Any) -> Any:
    """Read structured output across Pydantic AI's ``data``/``output`` naming change."""
    return getattr(result, "output", getattr(result, "data", None))


def _openai_chat_model(
    model_name: str,
    *,
    api_key: str | None = None,
    base_url: str | None = None,
    client: Any = None,
) -> Model:
    if _PAI_V2:
        provider = OpenAIProvider(
            openai_client=client
            or AsyncOpenAI(api_key=api_key, base_url=base_url)
        )
        return OpenAIChatModel(model_name, provider=provider)
    if client is not None:
        return OpenAIChatModel(model_name, openai_client=client)
    return OpenAIChatModel(model_name, base_url=base_url, api_key=api_key)


def build_pydantic_ai_model(
    llm: Any = None,
    provider: Optional[str] = None,
    model_name: Optional[str] = None,
) -> Model:
    """Build a PydanticAI model from a provider/model pair."""
    resolved_provider = (provider or "").strip().lower()
    if isinstance(llm, Model):
        if (
            resolved_provider == "test"
            or "test" in llm.__class__.__name__.lower()
            or (not model_name and not resolved_provider)
        ):
            return llm
        candidate_name = model_name or get_model_name(llm)
        if resolved_provider and candidate_name.lower().startswith(
            f"{resolved_provider}:"
        ):
            candidate_name = candidate_name[len(resolved_provider) + 1 :]
        if candidate_name == get_model_name(llm):
            return llm

    resolved_name = model_name or get_model_name(llm)
    resolved_provider = (provider or "").strip().lower()

    if not resolved_provider and llm is not None:
        cls_name = llm.__class__.__name__.lower()
        if "openrouter" in cls_name:
            resolved_provider = "openrouter"
        elif "azure" in cls_name:
            resolved_provider = "azure"
        elif "google" in cls_name or "gemini" in cls_name:
            resolved_provider = "google"
        elif "huggingface" in cls_name:
            resolved_provider = "huggingface"
        else:
            resolved_provider = "openai"

    provider_prefix = f"{resolved_provider}:"
    if resolved_name.lower().startswith(provider_prefix):
        resolved_name = resolved_name[len(provider_prefix) :]

    if resolved_provider == "openrouter":
        api_key = (
            settings.models_secrets.openrouter.api_key
            or os.getenv("OPENROUTER_API_KEY")
            or getattr(llm, "api_key", None)
            or "openrouter-placeholder"
        )
        base_url = (
            settings.models_secrets.openrouter.api_base
            or "https://openrouter.ai/api/v1"
        )
        headers = {}
        if settings.models_secrets.openrouter.site_url:
            headers["HTTP-Referer"] = settings.models_secrets.openrouter.site_url
        if settings.models_secrets.openrouter.app_name:
            headers["X-Title"] = settings.models_secrets.openrouter.app_name
        return OpenRouterPydanticAIModel(
            resolved_name,
            base_url=base_url,
            api_key=api_key,
            default_headers=headers or None,
        )

    if resolved_provider == "azure":
        from openai import AsyncAzureOpenAI

        azure_cfg = settings.models_secrets.azure
        client = AsyncAzureOpenAI(
            api_key=getattr(llm, "api_key", None)
            or azure_cfg.llm_api_key
            or os.getenv("AZURE_OPENAI_API_KEY", ""),
            azure_endpoint=getattr(llm, "azure_endpoint", None)
            or azure_cfg.endpoint
            or os.getenv("AZURE_OPENAI_ENDPOINT", ""),
            api_version=getattr(llm, "api_version", None)
            or azure_cfg.llm_api_version
            or "2024-02-01",
        )
        deployment = (
            getattr(llm, "engine", None) or azure_cfg.deployment_name or resolved_name
        )
        return _openai_chat_model(deployment, client=client)

    if resolved_provider == "google":
        api_key = (
            getattr(llm, "api_key", None)
            or os.getenv("GOOGLE_API_KEY")
            or os.getenv("GEMINI_API_KEY")
        )
        if _PAI_V2:
            return GoogleModel(
                resolved_name, provider=GoogleProvider(api_key=api_key)
            )
        from pydantic_ai.models.gemini import GeminiModel

        return GeminiModel(resolved_name, api_key=api_key)

    if resolved_provider == "huggingface":
        api_key = getattr(llm, "api_key", None) or os.getenv("HF_TOKEN") or "huggingface-placeholder"
        base_url = (
            getattr(llm, "api_base", None)
            or os.getenv("HF_INFERENCE_ENDPOINT")
            or os.getenv("OPENAI_BASE_URL")
        )
        return _openai_chat_model(resolved_name, api_key=api_key, base_url=base_url)

    api_key = (
        getattr(llm, "api_key", None)
        or settings.models_secrets.openai.api_key
        or os.getenv("OPENAI_API_KEY")
        or "openai-placeholder"
    )
    base_url = getattr(llm, "api_base", None) or os.getenv("OPENAI_BASE_URL")
    return _openai_chat_model(resolved_name, base_url=base_url, api_key=api_key)


def to_pydantic_ai_messages(messages: Optional[Sequence[Any]]) -> List[ModelMessage]:
    """Convert chat-history objects or dictionaries into PydanticAI messages."""
    if not messages:
        return []
    converted: List[ModelMessage] = []
    for msg in messages:
        if isinstance(msg, (ModelRequest, ModelResponse)):
            converted.append(msg)
            continue
        if isinstance(msg, dict):
            role = str(msg.get("role", "user")).lower()
            content = str(msg.get("content", "") or "")
        else:
            role_obj = getattr(msg, "role", "user")
            role = str(getattr(role_obj, "value", role_obj)).lower()
            content = str(getattr(msg, "content", "") or "")

        if role in {"assistant", "model"}:
            converted.append(ModelResponse(parts=[TextPart(content=content)]))
        else:
            converted.append(
                ModelRequest(
                    parts=[
                        UserPromptPart(content=get_user_prompt_content(msg, content))
                    ]
                )
            )
    return converted


def get_user_prompt_content(message: Any, text: Optional[str] = None):
    """Return user prompt content."""
    content = text if text is not None else str(getattr(message, "content", "") or "")
    blocks = getattr(message, "blocks", None)
    image_urls = [
        ImageUrl(url=f"data:image/webp;base64,{block.image}")
        for block in (blocks or [])
        if getattr(block, "image", None)
    ]
    return [content, *image_urls] if image_urls else content
