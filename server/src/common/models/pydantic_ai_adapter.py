"""PydanticAI model and message adapters for multi-provider LLM execution."""

from __future__ import annotations

import os
from typing import Any, List, Optional, Sequence

from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    TextPart,
    UserPromptPart,
)
from pydantic_ai.models import Model
from pydantic_ai.models.openai import OpenAIModel

from config.settings import settings


def get_model_name(llm: Any) -> str:
    """Extract a human-readable model name from a PydanticAI or legacy LLM object."""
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


def build_pydantic_ai_model(
    llm: Any = None,
    provider: Optional[str] = None,
    model_name: Optional[str] = None,
) -> Model:
    """Convert a legacy LLM wrapper or provider/model pair into a PydanticAI Model."""
    if isinstance(llm, Model):
        return llm

    resolved_name = model_name or get_model_name(llm)
    resolved_provider = (provider or "").strip().lower()

    if not resolved_provider and llm is not None:
        cls_name = llm.__class__.__name__.lower()
        if "openrouter" in cls_name:
            resolved_provider = "openrouter"
        elif "azure" in cls_name:
            resolved_provider = "azure"
        elif "ollama" in cls_name:
            resolved_provider = "ollama"
        elif "google" in cls_name or "gemini" in cls_name:
            resolved_provider = "google"
        elif "huggingface" in cls_name:
            resolved_provider = "huggingface"
        else:
            resolved_provider = "openai"

    if resolved_provider == "openrouter":
        api_key = (
            getattr(llm, "api_key", None)
            or settings.models_secrets.openrouter.api_key
            or os.getenv("OPENROUTER_API_KEY")
            or "openrouter-placeholder"
        )
        base_url = getattr(llm, "api_base", None) or "https://openrouter.ai/api/v1"
        return OpenAIModel(resolved_name, base_url=base_url, api_key=api_key)

    if resolved_provider == "ollama":
        base_url = getattr(llm, "base_url", None) or os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
        if not base_url.rstrip("/").endswith("/v1"):
            base_url = f"{base_url.rstrip('/')}/v1"
        return OpenAIModel(resolved_name, base_url=base_url, api_key="ollama")

    if resolved_provider == "azure":
        from openai import AsyncAzureOpenAI

        azure_cfg = settings.models_secrets.azure
        client = AsyncAzureOpenAI(
            api_key=getattr(llm, "api_key", None) or azure_cfg.llm_api_key or os.getenv("AZURE_OPENAI_API_KEY", ""),
            azure_endpoint=getattr(llm, "azure_endpoint", None) or azure_cfg.endpoint or os.getenv("AZURE_OPENAI_ENDPOINT", ""),
            api_version=getattr(llm, "api_version", None) or azure_cfg.llm_api_version or "2024-02-01",
        )
        deployment = getattr(llm, "engine", None) or azure_cfg.deployment_name or resolved_name
        return OpenAIModel(deployment, openai_client=client)

    if resolved_provider == "google":
        try:
            from pydantic_ai.models.gemini import GeminiModel

            api_key = (
                getattr(llm, "api_key", None)
                or os.getenv("GOOGLE_API_KEY")
                or os.getenv("GEMINI_API_KEY")
            )
            return GeminiModel(resolved_name, api_key=api_key)
        except Exception:
            pass

    api_key = (
        getattr(llm, "api_key", None)
        or settings.models_secrets.openai.api_key
        or os.getenv("OPENAI_API_KEY")
        or "openai-placeholder"
    )
    base_url = getattr(llm, "api_base", None) or os.getenv("OPENAI_BASE_URL")
    return OpenAIModel(resolved_name, base_url=base_url, api_key=api_key)


def to_pydantic_ai_messages(messages: Optional[Sequence[Any]]) -> List[ModelMessage]:
    """Convert LlamaIndex ChatMessage or dict history into PydanticAI ModelMessage list."""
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
            converted.append(ModelRequest(parts=[UserPromptPart(content=content)]))
    return converted
