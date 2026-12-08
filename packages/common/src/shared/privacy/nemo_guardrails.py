import logging
import os
import re
from collections.abc import Mapping
from contextvars import ContextVar
from functools import wraps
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

_LAST_GUARDRAIL_CATEGORIES: ContextVar[tuple[str, ...] | None] = ContextVar(
    "askme_last_guardrail_categories", default=None
)


def _normalize_policy_categories(policy_violations) -> tuple[str, ...]:
    """Keep only public Llama Guard category codes from rail metadata."""
    if not isinstance(policy_violations, (list, tuple)):
        return ()

    categories = []
    for violation in policy_violations:
        if not isinstance(violation, str):
            continue
        for category in re.findall(r"\bS(?:[1-9]|1[0-4])\b", violation.upper()):
            if category not in categories:
                categories.append(category)
    return tuple(categories)


def _capture_llama_guard_metadata(action):
    """Capture category metadata while preserving NeMo action injection/signature."""

    @wraps(action)
    async def capture(*args, **kwargs):
        outcome = await action(*args, **kwargs)
        metadata = getattr(outcome, "metadata", None)
        violations = (
            metadata.get("policy_violations")
            if isinstance(metadata, Mapping)
            else None
        )
        _LAST_GUARDRAIL_CATEGORIES.set(_normalize_policy_categories(violations))
        return outcome

    return capture


class GuardrailViolation(Exception):
    def __init__(
        self,
        stage: str,
        content: str = "",
        *,
        rail: str | None = None,
        categories: tuple[str, ...] = (),
        assessment: str | None = None,
    ) -> None:
        """Keep blocked content and safe classifier diagnostics for explanation."""
        self.stage = stage
        self.content = content
        self.rail = rail
        self.categories = categories
        self.assessment = assessment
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
            from nemoguardrails.library.llama_guard import (
                actions as llama_guard_actions,
            )
            from nemoguardrails.rails.llm.options import RailType
        except ImportError as exc:
            raise RuntimeError(
                "NeMo Guardrails is enabled but nemoguardrails is not installed."
            ) from exc

        guardrail = SettingsManager.get_instance().get_settings().guardrail
        rails_config = self._build_rails_config(guardrail)
        self._rails = LLMRails(RailsConfig.from_content(config=rails_config))
        # NeMo's public RailsResult exposes which flow blocked, but drops the
        # policy_violations metadata already returned by its Llama Guard action.
        # Wrap those actions to retain only the S-code diagnostics for this
        # async request; never retain the classifier's raw response or content.
        self._rails.register_action(
            _capture_llama_guard_metadata(llama_guard_actions.llama_guard_check_input)
        )
        self._rails.register_action(
            _capture_llama_guard_metadata(llama_guard_actions.llama_guard_check_output)
        )
        self._rail_type = RailType

    def check_prompt_injection(self, text: str) -> None:
        """Screen user input for prompt injection when NeMo Guardrails and injection checks are enabled."""
        if not self._enabled or not self._prompt_injection_enabled or not text:
            return
        for pattern in _PROMPT_INJECTION_PATTERNS:
            if pattern.search(text):
                raise GuardrailViolation(
                    "prompt_injection",
                    text,
                    rail="application_prompt_injection_check",
                    categories=("prompt_injection",),
                    assessment="pattern_match",
                )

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

        categories_token = _LAST_GUARDRAIL_CATEGORIES.set(None)
        rail_type = None
        if self._rail_type is not None:
            rail_type = [
                self._rail_type.INPUT if stage == "input" else self._rail_type.OUTPUT
            ]
        try:
            result = await self._rails.check_async(messages, rail_types=rail_type)
            categories = _LAST_GUARDRAIL_CATEGORIES.get() or ()
        finally:
            _LAST_GUARDRAIL_CATEGORIES.reset(categories_token)
        status = getattr(result.status, "value", result.status)
        if status == "blocked":
            rail = getattr(result, "rail", None) or "unknown"
            assessment = "category_returned" if categories else "category_unavailable"
            logging.getLogger(__name__).warning(
                "guardrail blocked stage=%s rail=%s categories=%s assessment=%s",
                stage,
                rail,
                ",".join(categories) if categories else "unknown",
                assessment,
            )
            raise GuardrailViolation(
                stage,
                original,
                rail=rail,
                categories=categories,
                assessment=assessment,
            )
        if status == "modified":
            if not isinstance(result.content, str):
                raise RuntimeError("NeMo Guardrails returned invalid modified content.")
            return result.content
        if status != "passed":
            raise RuntimeError(f"NeMo Guardrails returned unknown status: {status!r}")
        return original
