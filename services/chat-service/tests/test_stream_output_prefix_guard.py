import asyncio

from src.shared.privacy.nemo_guardrails import GuardrailViolation

from src.features.rag.chat.core.streaming_guard import StreamOutputPrefixGuard


class _FakeGuardrails:
    def __init__(self):
        self.calls = []

    async def check_output(self, query: str, content: str) -> str:
        self.calls.append((query, content))
        if content == "partial prefix":
            raise GuardrailViolation("output")
        return content


class _FakeLogger:
    def __init__(self):
        self.messages = []

    def info(self, message: str) -> None:
        self.messages.append(message)


def test_prefix_block_is_deferred_and_stops_stream_prefix_checks():
    guardrails = _FakeGuardrails()
    prefix_guard = StreamOutputPrefixGuard(
        guardrails, "build a RAG system", _FakeLogger()
    )

    async def check_prefixes():
        first = await prefix_guard.check("partial prefix")
        later = await prefix_guard.check("partial prefix plus the rest")
        final_answer = await guardrails.check_output(
            "build a RAG system", "complete safe answer"
        )
        return first, later, final_answer

    first, later, final_answer = asyncio.run(check_prefixes())

    assert first is None
    assert later is None
    assert prefix_guard.blocked is True
    assert final_answer == "complete safe answer"
    assert guardrails.calls == [
        ("build a RAG system", "partial prefix"),
        ("build a RAG system", "complete safe answer"),
    ]


def test_safe_prefix_passes_through():
    guardrails = _FakeGuardrails()
    prefix_guard = StreamOutputPrefixGuard(
        guardrails, "build a RAG system", _FakeLogger()
    )

    result = asyncio.run(prefix_guard.check("safe complete sentence."))

    assert result == "safe complete sentence."
    assert prefix_guard.blocked is False
