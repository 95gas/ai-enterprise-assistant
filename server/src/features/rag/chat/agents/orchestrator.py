import asyncio
import logging

from pydantic_ai import Agent

from config.settings import SettingsManager
from src.domain.knowledge.source import Source
from src.features.rag.chat.agents.deps import (
    ExecutionState,
    OrchestratorDeps,
    OrchestratorInput,
)
from src.features.rag.chat.agents.planner import IntentPlanner, SubTask
from src.features.rag.chat.agents.specialists import (
    generate_markdown_doc,
    read_attachments,
    run_code_specialist,
    summarize_sources,
)
from src.features.rag.chat.agents.synthesizer import (
    AnswerSynthesizer,
    cited_sources,
    fallback_answer,
)
from src.features.rag.chat.shared.agent_runtime.runtime import (
    AgentRuntime,
    Context,
    StartEvent,
    StopEvent,
)
from src.shared.models.pydantic_ai_adapter import get_model_name
from src.features.rag.chat.core.utils import normalize_chat_name

settings = SettingsManager.get_instance().get_settings()
logger = logging.getLogger(__name__)


class OrchestratorResponse(StopEvent):
    response: str
    sources: list[Source]
    generated_files: dict[str, str]
    input_tokens: int = 0
    output_tokens: int = 0
    llm_model: str
    chat_name: str | None = None


class OrchestratorAgent(AgentRuntime):
    def __init__(self, deps: OrchestratorDeps, request: OrchestratorInput) -> None:
        """Build the planner and synthesizer used for this chat turn."""
        self.deps = deps
        self.request = request
        self.planner = IntentPlanner(deps.agent_factory)
        self.synthesizer = AnswerSynthesizer(deps.agent_factory, deps.reporter)

    async def run_agent(
        self, context: Context, event: StartEvent
    ) -> OrchestratorResponse:
        """Run planned specialists and synthesize their findings into an answer."""
        del event
        request = self.request
        if not request.query.strip():
            raise ValueError("A user message is required.")

        state = ExecutionState(workspace_files=dict(request.workspace_files))
        state.add_sources(request.provided_sources)
        initial_progress = self.deps.reporter.start(
            "reasoning", "Reasoning", "Understanding your request"
        )
        title_task = self._generate_title() if request.generate_title else None
        if title_task is not None:
            chat_name, plan = await asyncio.gather(
                title_task, self.planner.plan(request.query, request, self.deps)
            )
        else:
            chat_name = None
            plan = await self.planner.plan(request.query, request, self.deps)
        self.deps.reporter.complete(
            initial_progress,
            "reasoning",
            "Reasoning",
            "Request planning complete",
        )

        fallback_query = plan.search_query.strip() or self.planner.contextualize_query(
            request.query, request.history
        )
        tasks = list(plan.tasks)
        if not tasks:
            tasks = [
                SubTask(action=action, sub_query=fallback_query)
                for action in plan.actions
            ]
        else:
            current = {task.action for task in tasks}
            tasks.extend(
                SubTask(action=action, sub_query=fallback_query)
                for action in plan.actions
                if action not in current
            )
        actions = {task.action for task in tasks}
        summaries: list[tuple[str, str]] = []
        independent = []
        read_tasks = [task for task in tasks if task.action == "read_files"]
        code_tasks = [task for task in tasks if task.action == "code"]

        for task in tasks:
            query = task.sub_query.strip() or fallback_query
            if task.action == "web_search" and self.deps.web_search is not None:
                independent.append(
                    self._search_and_summarize(
                        "Web research",
                        query,
                        self.deps.web_search.search,
                        settings.llm_searchweb,
                    )
                )
            elif task.action == "document_search" and self.deps.doc_search is not None:
                independent.append(
                    self._search_and_summarize(
                        "Document search",
                        query,
                        self.deps.doc_search.search,
                        settings.llm_searchdocs,
                    )
                )
            elif task.action == "read_files" and request.attachments:
                independent.append(self._read_attachments_isolated(query, state))
            elif task.action == "code" and not read_tasks:
                independent.append(self._run_code(query, state, summaries))

        results = await asyncio.gather(*independent, return_exceptions=True)
        errors: list[BaseException] = []
        for result in results:
            if isinstance(result, BaseException):
                logger.warning("Independent agent task failed: %s", result)
                errors.append(result)
                continue
            name, summary, sources = result
            if sources:
                state.add_sources(sources)
            if summary:
                summaries.append((name, summary))
        if errors and not summaries and len(errors) == len(independent):
            raise errors[0]

        if code_tasks and read_tasks:
            context_text = self._specialist_context(summaries, state.sources)
            _, code_summary, _ = await self._run_code(
                code_tasks[0].sub_query.strip() or fallback_query,
                state,
                summaries,
                context_text,
            )
            if code_summary:
                summaries.append(("Code", code_summary))
        if "write_markdown" in actions:
            markdown_summary = await generate_markdown_doc(
                self.deps.agent_factory,
                request.query,
                request.history,
                summaries,
                state.sources,
                state,
                self.deps.reporter,
            )
            summaries.append(("Markdown document", markdown_summary))

        answer = await self.synthesizer.synthesize(
            context, request.query, request.history, summaries, state.sources
        )
        if not answer.strip():
            answer = fallback_answer(summaries, state.sources)
        return OrchestratorResponse(
            response=answer,
            sources=cited_sources(answer, state.sources),
            generated_files=state.generated_files,
            input_tokens=self.deps.agent_factory.input_tokens,
            output_tokens=self.deps.agent_factory.output_tokens,
            llm_model=get_model_name(self.deps.agent_factory.llm),
            chat_name=chat_name,
        )

    async def _search_and_summarize(
        self, name, query, search, llm_config
    ) -> tuple[str, str, list[Source]]:
        """Search one source and summarize its results in an isolated state."""
        sources = await search(query, self.deps.reporter)
        local_state = ExecutionState()
        local_state.add_sources(sources)
        return (
            name,
            await summarize_sources(
                self.deps.agent_factory,
                "WebResearcher" if name == "Web research" else "DocumentResearcher",
                query,
                local_state.sources,
                llm_config,
            ),
            local_state.sources,
        )

    async def _read_attachments_isolated(
        self, query: str, state: ExecutionState
    ) -> tuple[str, str, list[Source]]:
        """Analyze uploaded attachments without mutating shared execution state."""
        isolated = ExecutionState(workspace_files=dict(state.workspace_files))
        summary = await read_attachments(
            self.deps.agent_factory,
            self.deps.vision_runner,
            self.request.attachments,
            query,
            isolated,
            self.deps.reporter,
            self.deps.user,
        )
        return "Uploaded files", summary, isolated.sources

    async def _run_code(
        self,
        query: str,
        state: ExecutionState,
        summaries: list[tuple[str, str]],
        specialist_context: str = "",
    ) -> tuple[str, str, list[Source]]:
        """Run the code specialist with workspace and retrieved context."""
        result = await run_code_specialist(
            self.deps.agent_factory,
            self.deps.code_sandbox,
            query,
            self.request.history,
            state.workspace_files,
            specialist_context or self._specialist_context(summaries, state.sources),
            self.deps.user,
            self.deps.session_id,
            self.request.approval_id,
            self.deps.reporter,
        )
        return "Code", result, []

    async def _generate_title(self) -> str:
        """Generate a concise chat title from the configured title prompt."""
        config = settings.llm_chat_name
        query = self.request.title_source or self.request.query
        if len(query) > 400:
            query = query[:200] + " [...] " + query[-200:]
        agent: Agent = self.deps.agent_factory.build(config, name="ChatTitle")
        result = await self.deps.agent_factory.run_agent(
            agent,
            config.user_prompt.format(query=query or "New conversation"),
            label="ChatTitle",
        )
        return normalize_chat_name(str(result.data or ""), query)

    @staticmethod
    def _specialist_context(
        summaries: list[tuple[str, str]], sources: list[Source]
    ) -> str:
        """Format specialist summaries and source excerpts as follow-up context."""
        parts = [
            f"{name}:\n{summary}" for name, summary in summaries if summary.strip()
        ]
        if sources:
            parts.append(
                "Retrieved Sources:\n"
                + "\n\n".join(
                    f"[{source.reference_id}] {source.filename}: "
                    f"{(source.text or '')[:5000]}"
                    for source in sources
                )
            )
        return "\n\n".join(parts)
