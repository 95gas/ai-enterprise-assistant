import inspect
from collections.abc import AsyncIterator, Callable
from typing import Any, Protocol

from pydantic_ai import Agent

from config.settings import LLMConfig
from src.shared.models.pydantic_ai_adapter import (
    agent_output_option,
    build_pydantic_ai_model,
    get_agent_output,
    get_model_name,
)


class TokenRecorder(Protocol):
    def __call__(
        self, request_tokens: int, response_tokens: int, model_name: str, label: str
    ) -> Any:
        """Record token usage for one labeled model invocation."""
        ...


class AgentFactory:
    def __init__(
        self,
        llm: Any,
        provider: str,
        token_recorder: TokenRecorder | None = None,
        agent_class: type[Agent] = Agent,
        model_builder: Callable[..., Any] = build_pydantic_ai_model,
    ) -> None:
        """Configure model construction and optional token-usage recording."""
        self.llm = llm
        self.provider = provider
        self.token_recorder = token_recorder
        self.agent_class = agent_class
        self.model_builder = model_builder
        self.input_tokens = 0
        self.output_tokens = 0

    def build(self, config: LLMConfig, **options: Any) -> Agent:
        """Build an agent using the requested model configuration and options."""
        if "result_type" in options and "output_type" not in options:
            options.update(agent_output_option(options.pop("result_type")))
        model_name = config.model_name
        provider = config.provider or self.provider
        if ":" in model_name:
            configured_provider, model_name = model_name.split(":", 1)
            provider = config.provider or configured_provider
        settings: dict[str, Any] = {
            "temperature": config.temperature,
            "max_tokens": config.max_tokens,
        }
        if provider.lower() == "openrouter":
            extra_body: dict[str, Any] = {"usage": {"include": True}}
            reasoning = config.get_reasoning_config()
            if reasoning is not None:
                extra_body["reasoning"] = reasoning
            settings["extra_body"] = extra_body
        options["model"] = self.model_builder(
            self.llm, provider=provider, model_name=model_name
        )
        options["model_settings"] = settings
        options.setdefault("system_prompt", config.system_prompt)
        return self.agent_class(**options)

    @staticmethod
    def output(result: Any) -> Any:
        """Get validated output across Pydantic AI's data/output API versions."""
        return get_agent_output(result)

    async def run_agent(
        self, agent: Agent, prompt: str, *, label: str, **kwargs: Any
    ) -> Any:
        """Run an agent to completion and record its token usage."""
        result = await agent.run(prompt, **kwargs)
        await self._record(result.usage(), agent, label)
        return result

    async def run_stream(
        self, agent: Agent, prompt: str, *, label: str, **kwargs: Any
    ) -> AsyncIterator[str]:
        """Yield streamed response text and record usage when streaming ends."""
        async with agent.run_stream(prompt, **kwargs) as result:
            try:
                async for text in result.stream_text():
                    yield text
            finally:
                await self._record(result.usage(), agent, label)

    async def _record(self, usage: Any, agent: Agent, label: str) -> None:
        """Accumulate token counts and invoke the configured usage recorder."""
        input_tokens = getattr(usage, "input_tokens", None)
        if input_tokens is None:
            input_tokens = getattr(usage, "request_tokens", 0)
        output_tokens = getattr(usage, "output_tokens", None)
        if output_tokens is None:
            output_tokens = getattr(usage, "response_tokens", 0)
        input_tokens = int(input_tokens or 0)
        output_tokens = int(output_tokens or 0)
        self.input_tokens += input_tokens
        self.output_tokens += output_tokens
        if self.token_recorder is None:
            return
        recorded = self.token_recorder(
            input_tokens,
            output_tokens,
            get_model_name(getattr(agent, "model", None)),
            label,
        )
        if inspect.isawaitable(recorded):
            await recorded
