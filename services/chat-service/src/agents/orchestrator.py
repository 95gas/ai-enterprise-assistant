import asyncio
import logging
import re

from config.settings import SettingsManager
from pydantic_ai import Agent

from src.domain.knowledge.source import Source
from src.features.rag.chat.agents.code_agent_config import is_code_agent_enabled
from src.features.rag.chat.agents.deps import (
    ExecutionState,
    OrchestratorDeps,
    OrchestratorInput,
)
from src.features.rag.chat.agents.planner import IntentPlan, IntentPlanner, SubTask
from src.features.rag.chat.agents.skills.registry import SkillRegistry
from src.features.rag.chat.agents.specialists import (
    generate_markdown_doc,
    read_attachments,
    run_code_specialist,
    run_filesystem_specialist,
    run_workspace_specialist,
    summarize_sources,
)
from src.features.rag.chat.agents.synthesizer import (
    AnswerSynthesizer,
    fallback_answer,
)
from src.features.rag.chat.core.utils import normalize_chat_name
from src.features.rag.chat.shared.agent_runtime.runtime import (
    AgentRuntime,
    Context,
    StartEvent,
    StopEvent,
)
from src.shared.hitl.gate import HITLApprovalRequired, default_hitl_gate
from src.shared.models.pydantic_ai_adapter import get_model_name

from ..core.citations import renumber_citations

settings = SettingsManager.get_instance().get_settings()
logger = logging.getLogger(__name__)

_SEARCH_ACTIONS = {"web_search", "document_search"}
_SPECIALIST_NAMES = {
    "web_search": "Web search",
    "document_search": "Document search",
    "read_files": "Uploaded-file reading",
    "write_markdown": "Markdown creation",
    "code": "Code specialist",
    "workspace": "Google Workspace",
    "filesystem": "Local filesystem",
}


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
        self.synthesizer = AnswerSynthesizer(
            deps.agent_factory, deps.reporter, deps.synthesis_config
        )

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
        approved_request, approved_action = self._approved_resume()
        initial_progress = None
        if approved_request is None:
            initial_progress = self.deps.reporter.start(
                "reasoning", "Reasoning", "Understanding your request"
            )

        if approved_request is not None:
            # The original turn already completed planning before it requested
            # approval. Resume at the approved specialist without replaying the
            # planning progress or asking the router to make a new decision.
            plan = IntentPlan(
                resolved_query=request.query,
                tasks=[
                    SubTask(
                        goal_id=1,
                        action=approved_action,
                        sub_query=request.query,
                        reason=f"Resume the exact approved {approved_action} operation.",
                    )
                ],
            )
            chat_name = (
                await self._generate_title() if request.generate_title else None
            )
            routing_detail = (
                f"selected={approved_action}; "
                f"approved_tool={approved_request.tool_name}; "
                f"why=resume the exact approved {approved_action} operation"
            )
        elif self.planner.is_small_talk(request.query, request):
            # Deterministic fast path: greetings need no routing model call.
            logger.info("Using small-talk routing fast path.")
            plan = IntentPlan()
            chat_name = await self._generate_title() if request.generate_title else None
            routing_detail = (
                "fast-path=small_talk; selected=none; "
                "why=greeting or small talk needs no specialist"
            )
        else:
            title_task = self._generate_title() if request.generate_title else None
            if title_task is not None:
                chat_name, plan = await asyncio.gather(
                    title_task, self.planner.plan(request.query, request, self.deps)
                )
            else:
                chat_name = None
                plan = await self.planner.plan(request.query, request, self.deps)
            available = self.planner.available_actions(
                request.query, request, self.deps
            )
            routing_detail = (
                f"available={','.join(available)}; "
                f"selected={','.join(plan.actions) or 'none'}"
            )
            if plan.unavailable_tasks:
                routing_detail += "; unavailable=" + ",".join(
                    dict.fromkeys(task.action for task in plan.unavailable_tasks)
                )
            # The planner emits one short clause per selected specialist
            # explaining *why* it was picked. Surface it in the reasoning
            # frame's `detail` so the persisted "Response details" panel can
            # show both the tool selected and the reason for selecting it.
            reasons = "; ".join(
                f"{task.action}: {task.reason}" for task in plan.tasks if task.reason
            )
            if reasons:
                routing_detail += f"; why={reasons}"

        if initial_progress is not None:
            self.deps.reporter.complete(
                initial_progress,
                "reasoning",
                "Reasoning",
                "Request planning complete",
                detail=routing_detail,
            )

        fallback_query = plan.resolved_query.strip() or request.query.strip()
        tasks: list[SubTask] = list(plan.tasks)
        actions = {task.action for task in tasks}

        summaries: list[tuple[str, str]] = []
        for unavailable_task in plan.unavailable_tasks:
            specialist_name = _SPECIALIST_NAMES.get(
                unavailable_task.action, unavailable_task.action
            )
            if unavailable_task.action == "workspace":
                unavailable_summary = (
                    "The user's email mailbox was not searched because Google "
                    "Workspace is unavailable for this chat turn. Ask the user to "
                    "enable the Google Workspace chat switch and connect an account "
                    "in Settings. Do not substitute internal-document or web results."
                )
            else:
                unavailable_summary = (
                    f"{specialist_name} was unavailable for this chat turn. The "
                    "requested work was not performed and no substitute specialist "
                    "was used."
                )
            summaries.append(
                (
                    f"{specialist_name} availability",
                    unavailable_summary,
                )
            )
        pending: list[tuple[str, str, object]] = []
        read_tasks = [task for task in tasks if task.action == "read_files"]
        code_tasks = [task for task in tasks if task.action == "code"]

        for task in tasks:
            query = task.sub_query.strip() or fallback_query
            if task.action == "web_search" and self.deps.web_search is not None:
                pending.append(
                    (
                        "web_search",
                        query,
                        self._search_and_summarize(
                            "Web research",
                            query,
                            self.deps.web_search.search,
                            settings.llm_searchweb,
                        ),
                    )
                )
            elif task.action == "document_search" and self.deps.doc_search is not None:
                pending.append(
                    (
                        "document_search",
                        query,
                        self._search_and_summarize(
                            "Document search",
                            query,
                            self.deps.doc_search.search,
                            settings.llm_searchdocs,
                        ),
                    )
                )
            elif task.action == "read_files" and request.attachments:
                pending.append(
                    ("read_files", query, self._read_attachments_isolated(query, state))
                )
            elif task.action == "code" and not read_tasks:
                pending.append(("code", query, self._run_code(query, state, summaries)))

        independent = [coroutine for _, _, coroutine in pending]
        results = await asyncio.gather(*independent, return_exceptions=True)
        errors: list[BaseException] = []
        for _entry, result in zip(pending, results):
            if isinstance(result, HITLApprovalRequired):
                # This is an expected pause, not a failed specialist task. Let
                # the API return the approval-required response immediately.
                raise result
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

        await self._retry_empty_search(pending, results, state, summaries)

        workspace_task = next(
            (task for task in tasks if task.action == "workspace"), None
        )
        if workspace_task is not None and self.deps.workspace_mcp is not None:
            workspace_result = await run_workspace_specialist(
                self.deps.agent_factory,
                self.deps.workspace_mcp,
                self.deps.workspace_tools,
                workspace_task.sub_query.strip() or fallback_query,
                request.history,
                self.deps.user,
                self.deps.session_id or "",
                request.approval_id,
                self.deps.reporter,
            )
            summaries.append(("Google Workspace", workspace_result))

        filesystem_task = next(
            (task for task in tasks if task.action == "filesystem"), None
        )
        if filesystem_task is not None and self.deps.filesystem is not None:
            filesystem_result = await run_filesystem_specialist(
                self.deps.agent_factory,
                self.deps.filesystem,
                self.deps.filesystem_tools,
                filesystem_task.sub_query.strip() or fallback_query,
                request.history,
                self.deps.user,
                self.deps.session_id or "",
                request.approval_id,
                self.deps.reporter,
            )
            summaries.append(("Local filesystem", filesystem_result))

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
        answer, cited_source_list = renumber_citations(answer, state.sources)
        return OrchestratorResponse(
            response=answer,
            sources=cited_source_list,
            generated_files=state.generated_files,
            input_tokens=self.deps.agent_factory.input_tokens,
            output_tokens=self.deps.agent_factory.output_tokens,
            llm_model=get_model_name(self.deps.agent_factory.llm),
            chat_name=chat_name,
        )

    def _approved_resume(self):
        """Return a validated approved request and its specialist action, if any."""
        approval_id = self.request.approval_id
        if not approval_id:
            return None, None

        tool_actions = {
            tool.get("name"): "workspace" for tool in self.deps.workspace_tools
        }
        tool_actions.update(
            {tool.get("name"): "filesystem" for tool in self.deps.filesystem_tools}
        )
        tool_actions["run_code_agent"] = "code"
        gates = (
            getattr(self.deps.workspace_mcp, "hitl_gate", None),
            getattr(self.deps.filesystem, "hitl_gate", None),
            default_hitl_gate,
        )
        for gate in gates:
            get_request = getattr(gate, "get_request", None)
            if not callable(get_request):
                continue
            candidate = get_request(approval_id)
            if (
                candidate is None
                or candidate.status != "approved"
                or candidate.user != self.deps.user
                or candidate.chat_id != self.deps.session_id
            ):
                continue
            action = tool_actions.get(candidate.tool_name)
            if action:
                return candidate, action
        return None, None

    @staticmethod
    def _has_usable_evidence(summary: str, sources: list[Source]) -> bool:
        """Return whether a search produced usable evidence for synthesis."""
        if not sources or not summary.strip():
            return False
        lowered = summary.casefold()
        return not any(
            marker in lowered
            for marker in (
                "no relevant evidence",
                "no useful results",
                "no search results",
            )
        )

    @staticmethod
    def _retry_query(query: str) -> str:
        """Broaden a failed query by dropping trailing entity hints and filler."""
        cleaned = re.sub(r"\s*\([^)]*\)\s*$", "", query.strip())
        words = cleaned.split()
        return " ".join(words[:10]) or cleaned

    async def _retry_empty_search(
        self,
        pending: list[tuple[str, str, object]],
        results: list[object],
        state: ExecutionState,
        summaries: list[tuple[str, str]],
    ) -> None:
        """Run at most one bounded recovery pass for an unproductive search."""
        failed_action = None
        failed_query = ""
        for (action, query, _), result in zip(pending, results):
            if action not in _SEARCH_ACTIONS or isinstance(result, BaseException):
                continue
            _, summary, sources = result
            if not self._has_usable_evidence(summary, sources):
                failed_action = action
                failed_query = query
                break
        if failed_action is None:
            return

        used = {action for action, _, _ in pending}
        alternative = (
            "web_search" if failed_action == "document_search" else "document_search"
        )
        alternative_enabled = (
            self.deps.web_search is not None
            if alternative == "web_search"
            else self.deps.doc_search is not None
        )
        if alternative in used or not alternative_enabled:
            alternative = failed_action
        search = (
            self.deps.web_search
            if alternative == "web_search"
            else self.deps.doc_search
        )
        if search is None:
            return
        config = (
            settings.llm_searchweb
            if alternative == "web_search"
            else settings.llm_searchdocs
        )
        name = "Web research" if alternative == "web_search" else "Document search"
        retry_query = self._retry_query(failed_query or self.request.query)
        progress_id = self.deps.reporter.start(
            "search_retry",
            "Retrying search",
            f"Trying {name.lower()} with a refined query",
            detail=f"{failed_action} produced no usable evidence",
        )
        try:
            _, summary, sources = await self._search_and_summarize(
                name, retry_query, search.search, config
            )
            if sources:
                state.add_sources(sources)
            if summary:
                summaries.append((name, summary))
            self.deps.reporter.complete(
                progress_id,
                "search_retry",
                "Retrying search",
                f"{name} finished",
                detail=f"action={alternative}; sources={len(sources)}",
            )
        except Exception as exc:  # noqa: BLE001 - a failed retry must not end the turn
            logger.warning("Bounded search retry failed: %s", exc)
            self.deps.reporter.error(
                progress_id,
                "search_retry",
                "Retrying search",
                "Search retry failed",
                detail=str(exc)[:300],
            )

    async def _search_and_summarize(
        self, name, query, search, llm_config
    ) -> tuple[str, str, list[Source]]:
        """Search one source and summarize its results in an isolated state."""
        sources = await search(query, self.deps.reporter)
        local_state = ExecutionState()
        local_state.add_sources(sources)
        evidence_size = sum(len(source.text or "") for source in local_state.sources)
        if evidence_size <= settings.SEARCH_SUMMARY_MAX_CHARS:
            # Small result sets are passed to synthesis verbatim; the extra LLM
            # summarization hop would only add latency and risk dropping details.
            lines = [
                f"[{source.reference_id}] {source.filename}: "
                f"{(source.text or '').strip().replace(chr(10), ' ')[:600]}"
                for source in local_state.sources
            ]
            return name, "\n".join(lines), local_state.sources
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
        if not is_code_agent_enabled():
            logger.info(
                "Code task selected while CodeAgent is disabled; skipping execution."
            )
            return (
                "Code",
                (
                    "Code execution was not performed because the CodeAgent is disabled "
                    "by deployment configuration. Any code or guidance provided in the "
                    "answer is unexecuted and has not been tested in this chat."
                ),
                [],
            )

        result = await run_code_specialist(
            self.deps.agent_factory,
            query,
            self.request.history,
            state.workspace_files,
            specialist_context or self._specialist_context(summaries, state.sources),
            self.deps.user,
            self.deps.session_id,
            self.request.approval_id,
            self.deps.reporter,
            web_search_enabled=self.deps.code_agent_web_search_enabled,
            approval_summary=self.request.query,
        )
        return "Code", result, []

    async def _generate_title(self) -> str:
        """Generate a concise chat title from the configured title prompt."""
        config = settings.llm_chat_name
        query = self.request.title_source or self.request.query
        if len(query) > 400:
            query = query[:200] + " [...] " + query[-200:]
        agent: Agent = self.deps.agent_factory.build(
            config,
            name=SkillRegistry.get(config.skill).agent_name,
        )
        result = await self.deps.agent_factory.run_agent(
            agent,
            config.user_prompt.format(query=query or "New conversation"),
            label="ChatTitle",
        )
        return normalize_chat_name(
            str(self.deps.agent_factory.output(result) or ""), query
        )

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
