import logging
import os
import re
from typing import Optional, Tuple

from config.settings import SettingsManager


_PROMPT_INJECTION_PATTERNS: Tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\bignore\s+(?:all\s+)?(?:previous|prior|above)\s+instructions?\b", re.I
    ),
    re.compile(
        r"\bdisregard\s+(?:all\s+)?(?:previous|prior|system)\s+instructions?\b", re.I
    ),
    re.compile(
        r"\breveal\s+(?:your\s+)?(?:system\s+prompt|hidden\s+instructions)\b", re.I
    ),
    re.compile(r"\bbypass\s+(?:all\s+)?(?:guardrails|safety|security|filters)\b", re.I),
    re.compile(
        r"\byou\s+are\s+now\s+(?:in\s+)?(?:DAN|developer|jailbreak)\s+mode\b", re.I
    ),
    re.compile(r"<\|im_start\|>\s*system", re.I),
)

_CONTRACT_EXPIRY_DOCUMENT_QUERY_PATTERNS: Tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(?:search|look|check|find|review|read)\b.{0,80}"
        r"\b(?:documents?|files?|records?)\b"
        r"|\b(?:documents?|files?|records?)\b.{0,80}"
        r"\b(?:search|look|check|find|review|read)\b"
        r"|\b(?:guarda|cerca|controlla|trova|leggi|consulta)\b.{0,60}"
        r"\b(?:(?:nei|nel|nella|nelle|i|le)\s+|tra\s+i\s+|tra\s+)?"
        r"(?:documenti|documento|file)\b"
        r"|\b(?:documenti|documento|file)\b.{0,60}"
        r"\b(?:guarda|cerca|controlla|trova|leggi|consulta)\b",
        re.I,
    ),
    re.compile(
        r"\bcontratt\w*.{0,80}\bscad\w*\b"
        r"|\bscad\w*.{0,80}\bcontratt\w*\b"
        r"|\bcontract\w*.{0,80}\b(?:expir\w*|end date|termination date)\b"
        r"|\b(?:expir\w*|end date|termination date).{0,80}\bcontract\w*\b",
        re.I,
    ),
)


class GuardrailViolation(Exception):
    def __init__(self, stage: str) -> None:
        """Initialize the GuardrailViolation instance."""
        self.stage = stage
        super().__init__(f"NeMo Guardrails blocked {stage}.")


class NemoGuardrailsService:
    """Runs configured NeMo input, prompt-injection, and output rails around chat responses."""

    @staticmethod
    def _build_rails_config(guardrail) -> dict:
        """Translate application guardrail settings to NeMo's config structure."""
        configured_rails = guardrail.rails
        input_rails = dict(configured_rails.get("input", {}))
        input_flows = list(input_rails.get("flows", []))
        if os.getenv("APP_ENV", "").strip().lower() == "development":
            # NeMo's no-endpoint fallback loads GPT-2 Large and runs synchronous
            # CPU perplexity checks in the chat request's event loop. Keep the
            # model-based Llama Guard rail and app-level injection checks, but
            # avoid that blocking fallback in local development.
            input_rails["flows"] = [
                flow
                for flow in input_flows
                if flow != "jailbreak detection heuristics"
            ]
            logging.getLogger(__name__).warning(
                "Local development: skipping NeMo's in-process GPT-2 jailbreak "
                "heuristic; Llama Guard and application prompt-injection checks remain enabled."
            )

        return {
            "models": [
                {
                    "type": "llama_guard",
                    "engine": guardrail.llm.provider,
                    "model": guardrail.llm.model_name,
                    "api_key_env_var": guardrail.llm.api_key_env_var,
                    "parameters": {
                        "base_url": guardrail.llm.base_url,
                        "max_tokens": guardrail.llm.max_tokens,
                    },
                }
            ],
            "rails": {
                "config": configured_rails.get("config", {}),
                "input": input_rails,
                "output": configured_rails.get("output", {}),
            },
            "prompts": configured_rails.get("prompts", []),
        }

    def __init__(
        self, rails=None, prompt_injection_enabled: Optional[bool] = None
    ) -> None:
        """Initialize the NemoGuardrailsService instance."""
        self._rails = rails
        self._rail_type = None
        if prompt_injection_enabled is None:
            self._prompt_injection_enabled = os.getenv(
                "NEMO_PROMPT_INJECTION_ENABLED", "true"
            ).strip().lower() in {"1", "true", "yes"}
        else:
            self._prompt_injection_enabled = prompt_injection_enabled

        if self._rails is not None:
            self._enabled = True
            return

        enabled = os.getenv("NEMO_GUARDRAILS_ENABLED", "false").strip().lower()
        self._enabled = enabled in {"1", "true", "yes"}
        if not self._enabled:
            return

        try:
            from nemoguardrails import LLMRails, RailsConfig
            from nemoguardrails.rails.llm.options import RailType
        except ImportError as exc:
            raise RuntimeError(
                "NeMo Guardrails is enabled but nemoguardrails is not installed."
            ) from exc

        guardrail = SettingsManager.get_instance().get_settings().guardrail
        rails_config = self._build_rails_config(guardrail)
        self._rails = LLMRails(RailsConfig.from_content(config=rails_config))
        self._rail_type = RailType

    def check_prompt_injection(self, text: str) -> None:
        """Screen user input for prompt injection when NeMo Guardrails and injection checks are enabled."""
        if not self._enabled or not self._prompt_injection_enabled or not text:
            return
        for pattern in _PROMPT_INJECTION_PATTERNS:
            if pattern.search(text):
                raise GuardrailViolation("prompt_injection")

    @staticmethod
    def _is_contract_expiry_document_query(text: str) -> bool:
        """Return whether the query asks about a contract expiry document."""
        return all(
            pattern.search(text) for pattern in _CONTRACT_EXPIRY_DOCUMENT_QUERY_PATTERNS
        )

    async def check_input(self, text: str) -> str:
        """Check input."""
        self.check_prompt_injection(text)
        # Llama Guard can mistake ordinary contract-date lookups for legal advice
        # or private-data requests. Document permissions and output moderation
        # still apply to this narrowly recognized retrieval question.
        if self._enabled and self._is_contract_expiry_document_query(text):
            return text
        return await self._check(
            [{"role": "user", "content": text}],
            stage="input",
            original=text,
        )

    async def check_output(self, user_input: str, text: str) -> str:
        """Check output."""
        return await self._check(
            [
                {"role": "user", "content": user_input},
                {"role": "assistant", "content": text},
            ],
            stage="output",
            original=text,
        )

    async def _check(self, messages, stage: str, original: str) -> str:
        """Check the requested value."""
        if self._rails is None:
            return original

        rail_type = None
        if self._rail_type is not None:
            rail_type = [
                self._rail_type.INPUT if stage == "input" else self._rail_type.OUTPUT
            ]
        result = await self._rails.check_async(messages, rail_types=rail_type)
        status = getattr(result.status, "value", result.status)
        if status == "blocked":
            raise GuardrailViolation(stage)
        if status == "modified":
            if not isinstance(result.content, str):
                raise RuntimeError("NeMo Guardrails returned invalid modified content.")
            return result.content
        if status != "passed":
            raise RuntimeError(f"NeMo Guardrails returned unknown status: {status!r}")
        return original
