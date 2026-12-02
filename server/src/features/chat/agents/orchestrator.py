import asyncio
import logging
import uuid
from typing import List, Optional

from pydantic_ai import Agent
from src.shared.models.pydantic_ai_adapter import build_pydantic_ai_model

from src.domain.knowledge.provenance import default_provenance_tracker
from src.features.chat.agents.answer_generation import (
    AnswerGenerationMixin,
    MarkdownDocument,
)
from src.features.chat.agents.planning import (
    Action,
    IntentPlan,
    PlanningMixin,
    SubTask,
)
from src.features.chat.agents.progress import ProgressMixin
from src.features.chat.agents.tool_execution import ToolExecutionMixin
from src.features.chat.components.attachments import (
    code_workspace_from_attachments,
    decode_chat_attachments,
)
from src.features.chat.components.code_sandbox import (
    run_code,
    validate_workspace,
    validate_workspace_files,
)
from src.features.chat.components.hitl import default_hitl_gate
from src.features.chat.schemas.schemas import Source
from src.features.chat.workflows.chat_workflow import BaseWorkflow
from src.features.chat.workflows.events import StreamingEvent
from src.features.chat.workflows.runtime import (
    Context,
    StartEvent,
    StopEvent,
    step,
)
from src.shared.models.messages import ChatMessage
from src.features.chat.agents import planning as planning_module
from src.features.chat.agents import tool_execution as tool_execution_module

settings = planning_module.settings
httpx = tool_execution_module.httpx

logger = logging.getLogger(__name__)


class OrchestratorResponse(StopEvent):
    response: str
    sources: List[Source]
    input_tokens: int
    output_tokens: int
    llm_model: str
    chat_name: Optional[str]


class OrchestratorAgent(
    ProgressMixin,
    PlanningMixin,
    ToolExecutionMixin,
    AnswerGenerationMixin,
    BaseWorkflow,
):
    name = "Orchestrator"

    def __init__(self, vision_llm=None, **kwargs):
        super().__init__(**kwargs)
        self.vision_llm = vision_llm or self._llm

    @property
    def default_hitl_gate(self):
        return globals()["default_hitl_gate"]

    @property
    def Agent(self):
        return globals()["Agent"]

    @property
    def build_pydantic_ai_model(self):
        return globals()["build_pydantic_ai_model"]

    @property
    def run_code(self):
        return globals()["run_code"]

    @step
    async def run_agent(self, ctx: Context, ev: StartEvent) -> OrchestratorResponse:
        """Coordinate planning, specialist tools, and answer generation."""
        chat_history: List[ChatMessage] = list(ev.chat_history or [])
        if not chat_history:
            raise ValueError("A user message is required.")

        user_query = str(chat_history[-1].content or "")
        attachments = decode_chat_attachments(getattr(ev, "uploaded_files", None) or [])
        workspace_files = dict(getattr(ev, "workspace_files", None) or {})
        workspace_files.update(code_workspace_from_attachments(attachments))
        if workspace_files:
            validate_workspace_files(workspace_files)

        state = {
            "sources": list(getattr(ev, "provided_sources", None) or []),
            "next_reference_id": 1,
            "workspace_files": workspace_files,
            "generated_files": [],
        }
        progress_id = str(uuid.uuid4())
        self._progress(
            ctx,
            progress_id,
            "start",
            "reasoning",
            "Reasoning",
            "Understanding your request",
        )
        history = chat_history[:-1]

        if getattr(ev, "generate_chat_name", False):
            chat_name, plan = await asyncio.gather(
                self.generate_chat_name(
                    chat_history,
                    getattr(ev, "chat_name_source", None),
                ),
                self._plan(ctx, user_query, history, attachments, ev),
            )
        else:
            chat_name = None
            plan = await self._plan(ctx, user_query, history, attachments, ev)
        self._progress(
            ctx,
            progress_id,
            "complete",
            "reasoning",
            "Reasoning",
            "Understanding your request",
        )
        summaries = []
        fallback_query = plan.search_query.strip() or self._contextualize_query(
            user_query, history
        )

        planned_tasks: List[SubTask] = list(plan.tasks)
        if not planned_tasks:
            planned_tasks = [
                SubTask(action=action, sub_query=fallback_query)
                for action in plan.actions
            ]
        else:
            existing_actions = {task.action for task in planned_tasks}
            for action in plan.actions:
                if action not in existing_actions:
                    planned_tasks.append(
                        SubTask(action=action, sub_query=fallback_query)
                    )

        planned_actions = {task.action for task in planned_tasks}
        parallel_tasks = []

        web_subqueries = [
            task.sub_query.strip() or fallback_query
            for task in planned_tasks
            if task.action == "web_search"
        ]
        if web_subqueries and getattr(ev, "web_search", False):
            unique_web_queries = list(dict.fromkeys(web_subqueries))
            for sub_query in unique_web_queries:
                label = (
                    f"Web research ({sub_query})"
                    if len(unique_web_queries) > 1
                    else "Web research"
                )
                parallel_tasks.append(
                    (label, self._web_research(ctx, sub_query, state))
                )

        doc_subqueries = [
            task.sub_query.strip() or fallback_query
            for task in planned_tasks
            if task.action == "document_search"
        ]
        if doc_subqueries and getattr(ev, "doc_search", False):
            unique_doc_queries = list(dict.fromkeys(doc_subqueries))
            for sub_query in unique_doc_queries:
                label = (
                    f"Document search ({sub_query})"
                    if len(unique_doc_queries) > 1
                    else "Document search"
                )
                parallel_tasks.append(
                    (label, self._document_research(ctx, sub_query, state))
                )

        if "read_files" in planned_actions and attachments:
            parallel_tasks.append(
                (
                    "Uploaded files",
                    self._read_files(ctx, attachments, user_query, state),
                )
            )

        code_requires_approval = (
            "code" in planned_actions and self._requests_code_execution(user_query)
        )
        code_requires_file_context = bool(attachments) and any(
            attachment.filename not in state["workspace_files"]
            for attachment in attachments
        )
        if (
            "code" in planned_actions
            and not code_requires_approval
            and not code_requires_file_context
        ):
            parallel_tasks.append(
                (
                    "Code",
                    self._generate_code(
                        ctx,
                        user_query,
                        history,
                        state["workspace_files"],
                        getattr(ev, "approval_id", None),
                    ),
                )
            )

        if parallel_tasks:
            results = await asyncio.gather(
                *(task for _, task in parallel_tasks),
                return_exceptions=True,
            )
            errors: list[BaseException] = []
            for (name, _), result in zip(parallel_tasks, results):
                if isinstance(result, BaseException):
                    logger.warning("Parallel task '%s' failed: %s", name, result)
                    errors.append(result)
                    continue
                if result:
                    summaries.append((name, result))
            if errors and not summaries and len(errors) == len(parallel_tasks):
                raise errors[0]

        if "code" in planned_actions and (
            code_requires_approval or code_requires_file_context
        ):
            specialist_context = self._build_specialist_and_source_context(
                summaries, state["sources"]
            )
            summary = await self._generate_code(
                ctx,
                user_query,
                history,
                state["workspace_files"],
                getattr(ev, "approval_id", None),
                specialist_context,
            )
            if summary:
                summaries.append(("Code", summary))

        if "write_markdown" in planned_actions:
            summary = await self._write_markdown(
                ctx,
                user_query,
                history,
                summaries,
                state["sources"],
                state["generated_files"],
            )
            if summary:
                summaries.append(("Markdown document", summary))

        answer = await self._synthesize(
            ctx, user_query, history, summaries, state["sources"]
        )
        if not answer.strip():
            answer = self._fallback_answer(summaries, state["sources"])
        if state["generated_files"]:
            links = [
                f"[Preview {filename}]"
                f"(/api/general/v0/chats/{self.chat_id}/files/{filename})"
                for filename in state["generated_files"]
            ]
            answer = f"{answer.rstrip()}\n\n" + "\n".join(links)

        input_text = "\n".join(str(message.content or "") for message in chat_history)
        input_tokens = await asyncio.to_thread(self.tokenizer.count, input_text)
        output_tokens = await asyncio.to_thread(self.tokenizer.count, answer)
        self.save_tokens(input_tokens, output_tokens, label=self.name)

        return OrchestratorResponse(
            response=answer,
            sources=self._cited_sources(answer, state["sources"]),
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            llm_model=self.get_model_name_from_llm(self._llm),
            chat_name=chat_name,
        )
