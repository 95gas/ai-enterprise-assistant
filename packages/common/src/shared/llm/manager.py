import asyncio
import random
import time
from typing import Any, AsyncGenerator, Generator, List, Optional, Union

from openai import APITimeoutError, RateLimitError
from pydantic import BaseModel
from pydantic_ai import Agent

from src.shared.connectors.postgres.base import PostgresManager
from src.shared.connectors.postgres.token import TokenRepo
from src.shared.logging.logger import DebugLogger
from src.shared.models.messages import ChatMessage
from src.shared.models.pydantic_ai_adapter import (
    agent_output_option,
    build_pydantic_ai_model,
    get_agent_output,
    get_user_prompt_content,
    get_model_name,
    to_pydantic_ai_messages,
)
from src.shared.models.tokenizer import TokenCounter
from src.shared.prompt_template import PromptTemplate


class LLMCallManager:
    """Runs provider models through PydanticAI and tracks token usage."""

    def __init__(
        self,
        db_manager: Optional[PostgresManager] = None,
        llm: Any = None,
        helper_llm: Any = None,
        user: Optional[str] = None,
        logger: Optional[DebugLogger] = None,
        max_retry: int = 5,
    ) -> None:
        """Initialize the LLMCallManager instance."""
        self.llm = llm
        self.helper_llm = helper_llm
        self.max_retry = max_retry
        self.user = user
        self.logger = logger or DebugLogger(
            user=user,
            class_name=self.__class__.__name__,
            main_feature="LLM_CALLS",
        )
        self.token_manager = TokenRepo(db_manager=db_manager) if db_manager else None
        self.model = build_pydantic_ai_model(llm)
        self.input_tokens = 0
        self.output_tokens = 0

    @staticmethod
    def get_model_name(client: Any) -> str:
        """Return model name."""
        return get_model_name(client)

    @staticmethod
    def get_provider_name(client: Any) -> str:
        """Return provider name."""
        name = client.__class__.__name__.lower()
        if "openrouter" in name:
            return "openrouter"
        if "azure" in name:
            return "azure"
        if "gemini" in name or "google" in name:
            return "google"
        if "huggingface" in name:
            return "huggingface"
        if "openai" in name:
            return "openai"
        raise TypeError(f"Unknown client type: {type(client).__name__}")

    def _record_tokens(self, prompt, messages, output_model, completion, label):
        """Record tokens."""
        provider = self.get_provider_name(self.llm)
        model_name = self.get_model_name(self.llm)
        tokenizer = TokenCounter(
            logger=self.logger,
            provider=provider,
            model_name=model_name,
        )
        input_content = str(prompt or "") + str(messages or "")
        if output_model:
            input_content += str(output_model.model_json_schema())
        input_tokens = tokenizer.count(input_content)
        output_tokens = tokenizer.count(str(completion))
        self.input_tokens += input_tokens
        self.output_tokens += output_tokens
        if self.token_manager:
            self.token_manager.save(
                user=self.user,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                llm_model=model_name,
                provider=provider,
                label=label or "UNDEFINED",
            )

    def _messages(self, messages: Optional[List[ChatMessage]], prompt: Optional[str]):
        """Build the message list for the LLM request."""
        all_messages = list(messages or [])
        if prompt:
            all_messages.insert(0, ChatMessage(role="system", content=prompt))
        if not all_messages:
            raise RuntimeError("No messages or prompt provided.")
        system_prompt = ""
        if (
            str(getattr(all_messages[0].role, "value", all_messages[0].role)).lower()
            == "system"
        ):
            system_prompt = str(all_messages.pop(0).content or "")
        last = all_messages[-1]
        user_prompt = get_user_prompt_content(last)
        history = to_pydantic_ai_messages(all_messages[:-1])
        return system_prompt, user_prompt, history

    async def _run_async(
        self,
        messages: Optional[List[ChatMessage]] = None,
        prompt: Optional[str] = None,
        output_model: Optional[type[BaseModel]] = None,
        streaming: bool = False,
        label: Optional[str] = None,
    ) -> AsyncGenerator[Any, None]:
        """Run async."""
        if streaming and output_model:
            raise RuntimeError("You cannot stream a structured output.")
        system_prompt, user_prompt, history = self._messages(messages, prompt)
        last_exception = None
        for attempt in range(self.max_retry):
            try:
                agent = Agent(
                    model=build_pydantic_ai_model(self.llm),
                    system_prompt=system_prompt,
                    name=label or self.__class__.__name__,
                    **agent_output_option(output_model),
                )
                if streaming:
                    completion = ""
                    async with agent.run_stream(
                        user_prompt,
                        message_history=history or None,
                    ) as result:
                        async for text in result.stream_text():
                            completion = text
                            yield completion
                else:
                    result = await agent.run(
                        user_prompt,
                        message_history=history or None,
                    )
                    completion = get_agent_output(result)
                    yield completion
                try:
                    await asyncio.to_thread(
                        self._record_tokens,
                        prompt,
                        messages,
                        output_model,
                        completion,
                        label,
                    )
                except Exception as exc:
                    self.logger.warning(f"Could not record LLM usage: {exc}")
                return
            except Exception as exc:
                last_exception = exc
                if (
                    isinstance(exc, (APITimeoutError, RateLimitError))
                    and self.helper_llm
                ):
                    self.logger.warning(
                        "Rate limit hit; switching to the helper model."
                    )
                    self.llm = self.helper_llm
                elif attempt + 1 < self.max_retry:
                    delay = min(2**attempt, 30) + random.random()
                    self.logger.warning(
                        f"LLM call failed; retrying in {delay:.1f}s: {exc}"
                    )
                    await asyncio.sleep(delay)
        raise RuntimeError("LLM call failed after maximum retries.") from last_exception

    async def _aexecute_llm_call(
        self,
        messages: List[ChatMessage] = None,
        prompt: str = None,
        streaming: bool = False,
        output_model: type[BaseModel] = None,
        label: str = None,
    ) -> AsyncGenerator[Any, None]:
        """Execute an LLM request asynchronously."""
        async for result in self._run_async(
            messages=messages,
            prompt=prompt,
            output_model=output_model,
            streaming=streaming,
            label=label,
        ):
            yield result

    def _execute_llm_call(
        self,
        messages: List[ChatMessage] = None,
        prompt: str = None,
        streaming: bool = False,
        output_model: type[BaseModel] = None,
        label: str = None,
    ) -> Generator[Any, None, None]:
        """Execute llm call."""
        if streaming:
            raise ValueError("Synchronous PydanticAI streaming is not supported.")
        system_prompt, user_prompt, history = self._messages(messages, prompt)
        agent = Agent(
            model=build_pydantic_ai_model(self.llm),
            system_prompt=system_prompt,
            name=label or self.__class__.__name__,
            **agent_output_option(output_model),
        )
        result = agent.run_sync(user_prompt, message_history=history or None)
        completion = get_agent_output(result)
        try:
            self._record_tokens(prompt, messages, output_model, completion, label)
        except Exception as exc:
            self.logger.warning(f"Could not record LLM usage: {exc}")
        yield completion

    async def acomplete(
        self,
        prompt: Union[str, PromptTemplate],
        label: Optional[str] = None,
        streaming: bool = False,
        output_model: type[BaseModel] = None,
    ):
        """Generate a completion asynchronously."""
        value = prompt.format() if isinstance(prompt, PromptTemplate) else prompt
        generator = self._aexecute_llm_call(
            prompt=value,
            label=label or getattr(prompt, "metadata", {}).get("prompt_name"),
            streaming=streaming,
            output_model=output_model,
        )
        if streaming:
            return generator
        result = None
        async for result in generator:
            pass
        return result

    async def achat(
        self,
        messages: List[ChatMessage],
        prompt: Union[str, PromptTemplate] = None,
        label: Optional[str] = None,
        streaming: bool = False,
        output_model: type[BaseModel] = None,
    ):
        """Send a chat completion request asynchronously."""
        prompt_text = prompt.format() if isinstance(prompt, PromptTemplate) else prompt
        generator = self._aexecute_llm_call(
            messages=messages,
            prompt=prompt_text,
            label=label or getattr(prompt, "metadata", {}).get("prompt_name"),
            streaming=streaming,
            output_model=output_model,
        )
        if streaming:
            return generator
        result = None
        async for result in generator:
            pass
        return result

    def complete(
        self,
        prompt: Union[str, PromptTemplate],
        label: Optional[str] = None,
        streaming: bool = False,
        output_model: type[BaseModel] = None,
    ):
        """Generate a completion."""
        value = prompt.format() if isinstance(prompt, PromptTemplate) else prompt
        return next(
            self._execute_llm_call(
                prompt=value,
                label=label,
                streaming=streaming,
                output_model=output_model,
            )
        )

    def chat(
        self,
        messages: List[ChatMessage],
        prompt: Union[str, PromptTemplate] = None,
        label: Optional[str] = None,
        streaming: bool = False,
        output_model: type[BaseModel] = None,
    ):
        """Send a chat completion request."""
        prompt_text = prompt.format() if isinstance(prompt, PromptTemplate) else prompt
        return next(
            self._execute_llm_call(
                messages=messages,
                prompt=prompt_text,
                label=label,
                streaming=streaming,
                output_model=output_model,
            )
        )
