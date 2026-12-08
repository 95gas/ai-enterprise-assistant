from typing import Any

from src.shared.privacy.nemo_guardrails import GuardrailViolation


class StreamOutputPrefixGuard:
    """Defer a streamed-prefix block until the complete answer can be checked."""

    def __init__(self, guardrails: Any, query: str, logger: Any) -> None:
        self.guardrails = guardrails
        self.query = query
        self.logger = logger
        self.blocked = False
        self.check_count = 0

    async def check(self, content: str, *, kind: str = "prose") -> str | None:
        if self.blocked:
            return None
        self.check_count += 1
        try:
            return await self.guardrails.check_output(self.query, content)
        except GuardrailViolation:
            # A short/incomplete prefix can look unsafe out of context. Stop
            # streaming answer text, but judge the full response before blocking.
            self.blocked = True
            self.logger.info(
                "chat_pipeline output_guardrail_prefix_blocked=true "
                "deferred_to_complete_response=true "
                f"prefix_check={self.check_count} prefix_kind={kind} "
                f"prefix_chars={len(content)}"
            )
            return None
