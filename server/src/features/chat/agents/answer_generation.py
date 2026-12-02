import re
import time
import uuid
from datetime import datetime
from typing import Optional

from pydantic import BaseModel

from config.settings import LLMConfig, SettingsManager
from src.features.chat.schemas.schemas import Source
from src.features.chat.workflows.events import StreamingEvent
from src.features.chat.workflows.runtime import Context
from src.shared.models.messages import ChatMessage
from src.shared.models.pydantic_ai_adapter import to_pydantic_ai_messages

settings = SettingsManager.get_instance().get_settings()


class MarkdownDocument(BaseModel):
    filename: str
    content: str


class AnswerGenerationMixin:
    async def _write_markdown(
        self,
        ctx: Context,
        query: str,
        history: list[ChatMessage],
        summaries: list[tuple[str, str]],
        sources: list[Source],
        generated_files: list[str],
    ) -> str:
        progress_id = str(uuid.uuid4())
        self._progress(ctx, progress_id, "start", "markdown_writer", "Markdown writer", "Creating the Markdown document")
        agent = self._build_agent(
            llm_config=settings.llm_markdown,
            result_type=MarkdownDocument,
            name="MarkdownWriter",
        )
        context = self._build_specialist_and_source_context(summaries, sources)
        conversation = "\n".join(
            f"{message.role}: {message.content}" for message in history[-6:]
        )
        result = await agent.run(
            settings.llm_markdown.user_prompt.format(
                history=conversation or "(none)",
                query=query,
                context=context or "(none)",
            )
        )
        document = result.data
        self._save_generated_file(document.filename, document.content, generated_files)
        self._progress(ctx, progress_id, "complete", "markdown_writer", "Markdown writer", f"Created {document.filename}")
        return f"Created Markdown file {document.filename}."

    async def _synthesize(
        self,
        ctx: Context,
        query: str,
        history: list[ChatMessage],
        summaries: list[tuple[str, str]],
        sources: list[Source],
    ) -> str:
        progress_id = str(uuid.uuid4())
        started = time.perf_counter()
        self._progress(ctx, progress_id, "start", "answer_synthesis", "Answer", "Writing your answer")
        today_str = datetime.now().strftime("%Y-%m-%d (%B %Y)")
        source_text = "\n\n".join(
            f"[{source.reference_id}] {source.filename}"
            + (f" ({source.uri})" if source.uri else "")
            + f":\n{self.truncate_text(source.text or '')}"
            for source in sources
        )
        specialist_text = "\n\n".join(
            f"{name}:\n{summary}" for name, summary in summaries
        )
        prompt = (
            f"Current Date: {today_str}\n"
            + settings.llm_synthesis.user_prompt.format(
                query=query,
                specialist_findings=specialist_text or "(no specialist was needed)",
                citations=source_text or "(none)",
            )
        )
        answer = ""
        try:
            agent = self._build_agent(
                llm_config=settings.llm_synthesis,
                name="AnswerSynthesizer",
            )
            history_messages = to_pydantic_ai_messages(history[-6:])
            async with agent.run_stream(
                prompt, message_history=history_messages or None
            ) as result:
                async for text in result.stream_text():
                    answer = text
                    if text:
                        ctx.write_event_to_stream(
                            StreamingEvent(msg=text, is_answer=True)
                        )
        except Exception:
            self._progress(
                ctx,
                progress_id,
                "error",
                "answer_synthesis",
                "Answer",
                "Answer generation failed",
                int((time.perf_counter() - started) * 1000),
            )
            raise

        if answer.strip():
            final_answer = answer
        else:
            final_answer = self._fallback_answer(summaries, sources)
            if final_answer:
                ctx.write_event_to_stream(
                    StreamingEvent(msg=final_answer, is_answer=True)
                )
        self._progress(
            ctx,
            progress_id,
            "complete",
            "answer_synthesis",
            "Answer",
            "Answer ready",
            int((time.perf_counter() - started) * 1000),
        )
        return final_answer

    def _build_specialist_and_source_context(
        self,
        summaries: list[tuple[str, str]],
        sources: list[Source],
    ) -> str:
        parts = [
            f"{name}:\n{summary}" for name, summary in summaries if summary.strip()
        ]
        if sources:
            source_lines = [
                f"[{source.reference_id}] {source.filename}"
                + (f" ({source.uri})" if source.uri else "")
                + f":\n{self.truncate_text(source.text or '')}"
                for source in sources
            ]
            parts.append("Retrieved Sources:\n" + "\n\n".join(source_lines))
        return "\n\n".join(parts)

    async def _summarize_sources(
        self,
        name: str,
        query: str,
        sources: list[Source],
        llm_config: LLMConfig,
    ) -> str:
        evidence = "\n\n".join(
            f"[{source.reference_id}] {source.filename}\n{(source.text or '')[:2500]}"
            for source in sources
        )
        return await self._summarize(
            name,
            query,
            evidence or "(No search results.)",
            llm_config,
        )

    async def _summarize(
        self,
        name: str,
        query: str,
        evidence: str,
        llm_config: LLMConfig,
    ) -> str:
        agent = self._build_agent(llm_config=llm_config, name=name)
        result = await agent.run(
            llm_config.user_prompt.format(query=query, evidence=evidence)
        )
        return str(result.data or "").strip()

    @staticmethod
    def _cited_sources(answer: str, sources: list[Source]) -> list[Source]:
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

    @staticmethod
    def _fallback_answer(
        summaries: list[tuple[str, str]],
        sources: Optional[list[Source]] = None,
    ) -> str:
        useful = [
            f"**{name}:** {summary}" for name, summary in summaries if summary.strip()
        ]
        if sources:
            source_snippets = [
                f"[{source.reference_id}] {source.filename}: {(source.text or '')[:600]}"
                for source in sources
                if (source.text or "").strip()
            ]
            if source_snippets:
                useful.append("**Sources:**\n" + "\n\n".join(source_snippets))
        return "\n\n".join(useful) or (
            "I couldn't generate a complete answer this time. Please try again."
        )
