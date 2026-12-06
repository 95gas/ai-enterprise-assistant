import re
import time
from datetime import datetime

from pydantic_ai import Agent

from config.settings import SettingsManager
from src.domain.knowledge.source import Source
from src.features.rag.chat.agents.skills.registry import SkillRegistry
from src.features.rag.chat.shared.agent_runtime.events import (
    AnswerChunkEvent,
    ProgressReporter,
)
from src.features.rag.chat.shared.agent_runtime.llm_factory import AgentFactory
from src.features.rag.chat.shared.agent_runtime.runtime import Context
from src.shared.logging.logger import DebugLogger
from src.shared.models.messages import ChatMessage
from src.shared.models.pydantic_ai_adapter import to_pydantic_ai_messages

settings = SettingsManager.get_instance().get_settings()
logger = DebugLogger(class_name="AnswerSynthesizer", main_feature="CHAT")


def truncate_text(text: str) -> str:
    """Trim long source text while retaining its beginning and ending."""
    if len(text) < 5000:
        return text.strip()
    return text[:2500].strip() + "..\n[...]\n.." + text[-2500:].strip()


def cited_sources(answer: str, sources: list[Source]) -> list[Source]:
    """Return only sources referenced by citation numbers in the answer."""
    normalized = answer.translate(
        str.maketrans(
            {
                "\u2012": "-",
                "\u2013": "-",
                "\u2014": "-",
                "\u2212": "-",
            }
        )
    )
    available_ids = {
        source.reference_id for source in sources if source.reference_id is not None
    }
    cited_ids = set()
    for content in re.findall(r"\[([\d\s,-]+)\]", normalized):
        for match in re.finditer(r"(\d+)(?:\s*-\s*(\d+))?", content):
            start = int(match.group(1))
            end = int(match.group(2)) if match.group(2) else start
            if end < start:
                start, end = end, start
            cited_ids.update(
                reference_id
                for reference_id in available_ids
                if start <= reference_id <= end
            )
    return [source for source in sources if source.reference_id in cited_ids]


def fallback_answer(
    summaries: list[tuple[str, str]], sources: list[Source] | None = None
) -> str:
    """Build a readable answer from specialist summaries when synthesis is empty."""
    useful = [
        f"**{name}:** {summary}" for name, summary in summaries if summary.strip()
    ]
    if sources:
        excerpts = [
            f"[{source.reference_id}] {source.filename}: {(source.text or '')[:600]}"
            for source in sources
            if (source.text or "").strip()
        ]
        if excerpts:
            useful.append("**Sources:**\n" + "\n\n".join(excerpts))
    if not useful:
        logger.warning(
            "Answer synthesis produced no text, and no usable specialist summaries "
            f"or source excerpts were available; returning the generic fallback "
            f"(summaries={len(summaries)}, sources={len(sources or [])})."
        )
        return "I couldn't generate a complete answer this time. Please try again."
    return "\n\n".join(useful)


class AnswerSynthesizer:
    def __init__(self, factory: AgentFactory, reporter: ProgressReporter) -> None:
        """Initialize answer generation with the shared agent and progress services."""
        self.factory = factory
        self.reporter = reporter

    async def synthesize(
        self,
        context: Context,
        query: str,
        history: list[ChatMessage],
        summaries: list[tuple[str, str]],
        sources: list[Source],
    ) -> str:
        """Stream a user-facing answer grounded in specialist findings and sources."""
        progress_id = self.reporter.start(
            "answer_synthesis", "Answer", "Writing your answer"
        )
        config = settings.llm_synthesis
        source_text = "\n\n".join(
            f"[{source.reference_id}] {source.filename}"
            + (f" ({source.uri})" if source.uri else "")
            + f":\n{truncate_text(source.text or '')}"
            for source in sources
        )
        specialist_text = "\n\n".join(
            f"{name}:\n{summary}" for name, summary in summaries
        )
        prompt = (
            f"Current Date: {datetime.now().strftime('%Y-%m-%d (%B %Y)')}\n"
            + config.user_prompt.format(
                query=query,
                specialist_findings=specialist_text or "(no specialist was needed)",
                citations=source_text or "(none)",
            )
        )
        try:
            model_started = time.perf_counter()
            logger.info("chat_pipeline stage_start=answer_synthesis_model")
            agent: Agent = self.factory.build(
                config,
                name=SkillRegistry.get(config.skill).agent_name,
            )
            answer = ""
            first_chunk = True
            async for text in self.factory.run_stream(
                agent,
                prompt,
                label="AnswerSynthesizer",
                message_history=to_pydantic_ai_messages(history[-6:]) or None,
            ):
                if first_chunk:
                    logger.info(
                        f"chat_pipeline stage_first_chunk=answer_synthesis_model "
                        f"elapsed_ms={(time.perf_counter() - model_started) * 1000:.1f}"
                    )
                    first_chunk = False
                answer = text
                if text:
                    context.write_event_to_stream(AnswerChunkEvent(text=text))
            logger.info(
                f"chat_pipeline stage_done=answer_synthesis_model "
                f"elapsed_ms={(time.perf_counter() - model_started) * 1000:.1f}"
            )
            if not answer.strip():
                answer = fallback_answer(summaries, sources)
                if answer:
                    context.write_event_to_stream(AnswerChunkEvent(text=answer))
            self.reporter.complete(
                progress_id, "answer_synthesis", "Answer", "Answer ready"
            )
            return answer
        except Exception:
            self.reporter.error(
                progress_id,
                "answer_synthesis",
                "Answer",
                "Answer generation failed",
            )
            raise
