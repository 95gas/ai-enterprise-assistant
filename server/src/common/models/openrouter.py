"""OpenRouter-specific LlamaIndex model wrappers.

OpenRouter exposes an OpenAI-compatible API, but it serves custom model ids such
as ``openrouter/free`` and ``nvidia/nemotron-3.5-embed-8b:free``. LlamaIndex's
``OpenAI`` implementation resolves ``metadata`` (and its tokenizer) by looking
the model name up in a hard-coded table of OpenAI models, which fails for those
ids. These wrappers keep the OpenAI-compatible request/response behaviour while
supplying the metadata LlamaIndex needs.
"""

import tiktoken
from llama_index.core.base.llms.types import LLMMetadata, MessageRole
from llama_index.llms.openai import OpenAI


class OpenRouterLLM(OpenAI):
    """OpenAI-compatible chat model for any model hosted on OpenRouter."""

    context_window: int = 4096
    is_function_calling_model: bool = True

    @property
    def metadata(self) -> LLMMetadata:
        """Return metadata without looking the model up in OpenAI's tables."""
        return LLMMetadata(
            context_window=self.context_window,
            num_output=self.max_tokens or -1,
            is_chat_model=True,
            is_function_calling_model=self.is_function_calling_model,
            model_name=self.model,
            system_role=MessageRole.SYSTEM,
        )

    def get_encoding(self):
        """Use a stable fallback tokenizer for arbitrary OpenRouter models."""
        try:
            return tiktoken.encoding_for_model(self.model)
        except KeyError:
            return tiktoken.get_encoding("cl100k_base")
