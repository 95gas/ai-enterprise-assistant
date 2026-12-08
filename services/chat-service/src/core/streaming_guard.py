from typing import Any

from src.shared.privacy.nemo_guardrails import GuardrailViolation


class StreamOutputPrefixGuard:
    """Check streamed answer prefixes without exposing a blocked prefix."""

    def __init__(self, guardrails: Any, query: str, logger: Any) -> None:
        self.guardrails = guardrails
        self.query = query
        self.logger = logger
        self.blocked = False

    async def check(self, prefix: str) -> str | None:
        if self.blocked:
            return None
        try:
            return await self.guardrails.check_output(self.query, prefix)
        except GuardrailViolation:
            self.blocked = True
            if self.logger is not None:
                self.logger.info("stream_output_prefix blocked; withholding prefix")
            return None
