import logging
import re
import time
from datetime import datetime
from typing import Any, Literal

from config.settings import SettingsManager
from pydantic import BaseModel, Field, create_model
from pydantic_ai import Agent

from src.features.rag.chat.agents.deps import OrchestratorDeps, OrchestratorInput
from src.features.rag.chat.agents.skills.registry import (
    SkillRegistry,
    render_skill_template,
)
from src.features.rag.chat.shared.agent_runtime.llm_factory import AgentFactory
from src.shared.models.pydantic_ai_adapter import to_pydantic_ai_messages

from .local_filesystem_routing import should_force_local_filesystem

settings = SettingsManager.get_instance().get_settings()
logger = logging.getLogger(__name__)

_MAILBOX_SOURCE = re.compile(
    r"\b(gmail|inbox|mailbox|mail box|e-?mails?|posta elettronica)\b",
    re.IGNORECASE,
)
_MAILBOX_OPERATION = re.compile(
    r"\b(latest|last|newest|most recent|received|sent|search|find|read|show|"
    r"summari[sz]e|open|reply|forward|archive|delete|check|look for|"
    r"ultima|ultimo|ultime|ultimi|recente|ricevut\w*|inviat\w*|cerc\w*|"
    r"trov\w*|legg\w*|mostr\w*|riassum\w*|cerca|trova|leggi|"
    r"收件箱|邮件|電子郵件|最新|收到|搜尋|搜索|閱讀|读取|查看)\b",
    re.IGNORECASE,
)
_DOCUMENT_SOURCE = re.compile(
    r"\b(in|from|within|search|find|compare with|compared with)\s+"
    r"(the\s+)?(company\s+|internal\s+|our\s+)?"
    r"(documents?|docs?|files?|knowledge base)\b|"
    r"\b(document|doc|file|knowledge base)\s+(about|for|on)\b",
    re.IGNORECASE,
)
_CONTEXTUAL_RETRY = {
    "again",
    "try again",
    "retry",
    "riprova",
    "riproviamo",
    "reprova",
    "encore",
    "继续",
    "再试一次",
}

Action = Literal[
    "web_search",
    "document_search",
    "read_files",
    "write_markdown",
    "code",
    "workspace",
    "filesystem",
]

# Descriptions are injected with per-turn availability for every specialist.
SPECIALIST_DESCRIPTIONS: dict[str, str] = SkillRegistry.router_descriptions()


class SubTask(BaseModel):
    goal_id: int = Field(
        description=(
            "Stable identifier for the distinct user goal this task serves. Tasks "
            "for alternate sources of the same goal share an identifier; separate "
            "user requests use different identifiers."
        )
    )
    action: Action = Field(
        description=(
            "The specialist that is the correct source for this subtask, whether "
            "or not it is available in this turn."
        )
    )
    sub_query: str = Field(
        description=(
            "Self-contained, keyword-rich instruction for the specialist based on "
            "the rewritten current request."
        )
    )
    reason: str = Field(
        default="",
        description="One short clause explaining why this specialist is required.",
    )


class IntentPlan(BaseModel):
    resolved_query: str = ""
    tasks: list[SubTask] = Field(
        default_factory=list,
        description="Specialist subtasks selected for this request.",
    )
    unavailable_tasks: list[SubTask] = Field(default_factory=list)

    @property
    def actions(self) -> list[str]:
        """Return the selected actions in stable first-use order."""
        return list(dict.fromkeys(task.action for task in self.tasks))


class QueryRewriteResult(BaseModel):
    """Typed output from the history-aware query rewrite stage."""

    rewritten_query: str = Field(
        description="A concise standalone version of the current user request."
    )


def build_router_plan_type() -> type[BaseModel]:
    """Build a typed result that can express intended but unavailable actions."""
    sub_task_type = create_model(
        "RouterSubTask",
        goal_id=(
            int,
            Field(
                description=(
                    "Stable identifier for the distinct user goal. Reuse the same "
                    "identifier for tasks that serve the same goal; use different "
                    "identifiers for separate user requests."
                )
            ),
        ),
        action=(
            Action,
            Field(
                description=(
                    "The specialist that best matches the user's intent, including "
                    "when that specialist is unavailable."
                )
            ),
        ),
        sub_query=(
            str,
            Field(
                description=(
                    "Self-contained, keyword-rich instruction for the specialist, "
                    "with all references resolved."
                )
            ),
        ),
        reason=(
            str,
            Field(default="", description="Why this specialist is needed."),
        ),
    )
    return create_model(
        "RouterPlan",
        tasks=(
            list[sub_task_type],  # type: ignore[valid-type]
            Field(
                default_factory=list,
                description=(
                    "Specialist tasks required by the user. Include the intended "
                    "specialist even when it is unavailable; runtime policy filters "
                    "unavailable tasks before execution."
                ),
            ),
        ),
    )


def filter_unavailable_tasks(
    raw_tasks: list[Any], allowed: list[str], fallback_query: str
) -> tuple[list[SubTask], list[SubTask]]:
    """Separate work by availability and block same-goal source substitution."""
    available_tasks: list[SubTask] = []
    unavailable_tasks: list[SubTask] = []
    blocked_goals = {
        getattr(task, "goal_id", None)
        for task in raw_tasks
        if str(getattr(task, "action", "")) in SPECIALIST_DESCRIPTIONS
        and str(getattr(task, "action", "")) not in allowed
        and getattr(task, "goal_id", None) is not None
    }
    seen: set[tuple[str, Any]] = set()
    for task in raw_tasks:
        action = str(getattr(task, "action", ""))
        if action not in SPECIALIST_DESCRIPTIONS:
            continue
        goal_id = getattr(task, "goal_id", None)
        if action in allowed and goal_id in blocked_goals:
            logger.info(
                "IntentRouter suppressed %s for unavailable goal_id=%s",
                action,
                goal_id,
            )
            continue
        task_key = (action, goal_id)
        if task_key in seen:
            continue
        seen.add(task_key)
        normalized = SubTask(
            goal_id=int(goal_id) if goal_id is not None else 0,
            action=action,  # type: ignore[arg-type]
            sub_query=(str(getattr(task, "sub_query", "")).strip() or fallback_query),
            reason=str(getattr(task, "reason", "") or "").strip(),
        )
        if action in allowed:
            available_tasks.append(normalized)
        else:
            unavailable_tasks.append(normalized)
    return available_tasks, unavailable_tasks


def _set_span_attributes(**attributes: str) -> None:
    """Attach routing diagnostics to the current OpenTelemetry span when present."""
    try:
        from opentelemetry import trace

        span = trace.get_current_span()
        if span is not None:
            for key, value in attributes.items():
                span.set_attribute(f"chat.router.{key}", value)
    except Exception:  # pragma: no cover - telemetry is optional
        logger.debug("Could not attach router span attributes", exc_info=True)


class IntentPlanner:
    def __init__(self, agent_factory: AgentFactory) -> None:
        """Create a planner backed by the shared agent factory."""
        self.agent_factory = agent_factory
        self.query_rewriter = QueryRewriter(agent_factory)

    @staticmethod
    def available_actions(
        query: str, request: OrchestratorInput, deps: OrchestratorDeps
    ) -> list[str]:
        """Return the specialists permitted for the current turn."""
        del query
        allowed: list[str] = []
        if getattr(deps, "doc_search", None) is not None:
            allowed.append("document_search")
        if getattr(deps, "web_search", None) is not None:
            allowed.append("web_search")
        if request.attachments:
            allowed.append("read_files")
        allowed.extend(["write_markdown", "code"])
        if getattr(deps, "workspace_mcp", None) is not None:
            allowed.append("workspace")
        if getattr(deps, "filesystem", None) is not None:
            allowed.append("filesystem")
        return allowed

    @staticmethod
    def is_small_talk(query: str, request: OrchestratorInput) -> bool:
        """Detect greetings and thanks that need no tools at all."""
        if (
            request.history
            or request.attachments
            or request.workspace_files
            or request.provided_sources
        ):
            return False
        normalized = re.sub(r"[\s!?.,]+", " ", query.strip().casefold()).strip()
        return bool(
            re.fullmatch(
                r"(hi|hello|hey|good (morning|afternoon|evening)|"
                r"thanks|thank you|thx|bye|goodbye|ciao|grazie|"
                r"你好|谢谢|再见|ok|okay)",
                normalized,
            )
        )

    async def plan(
        self, query: str, request: OrchestratorInput, deps: OrchestratorDeps
    ) -> IntentPlan:
        """Rewrite from chat context first, then plan specialists for that request."""
        planner_query = await self.query_rewriter.rewrite(query, request)
        config = settings.llm_intent
        allowed = self.available_actions(query, request, deps)
        unavailable = [
            action for action in SPECIALIST_DESCRIPTIONS if action not in allowed
        ]
        descriptions = "\n".join(
            f"- {action} ({'available' if action in allowed else 'unavailable'}): "
            f"{description}"
            for action, description in SPECIALIST_DESCRIPTIONS.items()
        )
        system_prompt = render_skill_template(
            config.system_prompt,
            available=", ".join(allowed) or "(none)",
            unavailable=", ".join(unavailable) or "(none)",
            descriptions=descriptions,
            examples=getattr(config, "examples", "") or "(none)",
        )
        user_prompt = config.user_prompt.format(
            catalog=", ".join(request.document_catalog[:20]) or "(none)",
            attachments=", ".join(
                name
                for name in (
                    getattr(attachment, "filename", "")
                    for attachment in request.attachments
                )
                if name
            )
            or "(none)",
            workspace=", ".join(request.workspace_files or {}) or "(none)",
            query=planner_query,
        )

        result_type = build_router_plan_type()
        agent_name = (
            SkillRegistry.get(config.skill).agent_name
            if config.skill
            else "IntentRouter"
        )
        agent: Agent = self.agent_factory.build(
            config,
            result_type=result_type,
            name=agent_name,
            system_prompt=system_prompt,
        )
        model_started = time.perf_counter()
        logger.info("chat_pipeline stage_start=intent_router_model")
        result = await self.agent_factory.run_agent(
            agent,
            user_prompt,
            label="IntentRouter",
        )
        logger.info(
            "chat_pipeline stage_done=intent_router_model elapsed_ms=%.1f",
            (time.perf_counter() - model_started) * 1000,
        )
        raw_plan: Any = self.agent_factory.output(result)
        raw_tasks = list(getattr(raw_plan, "tasks", None) or [])
        # Rewriting is deliberately complete before this point. The router only
        # classifies the standalone request and must not reinterpret history.
        resolved_query = planner_query
        tasks, unavailable_tasks = filter_unavailable_tasks(
            raw_tasks, allowed, resolved_query
        )

        if not settings.STRICT_ROUTER_ENABLED:
            tasks = self._apply_legacy_overrides(
                resolved_query, request, allowed, tasks
            )

        tasks, unavailable_tasks = self._apply_mailbox_source_policy(
            planner_query,
            resolved_query,
            request,
            allowed,
            tasks,
            unavailable_tasks,
        )

        if should_force_local_filesystem(
            planner_query, allowed, [task.action for task in tasks]
        ):
            # Put the required task first so it survives the six-task limit.
            tasks.insert(
                0,
                SubTask(
                    goal_id=0,
                    action="filesystem",
                    sub_query=resolved_query,
                    reason=(
                        "The user explicitly requested a search or read of local files."
                    ),
                ),
            )

        plan = IntentPlan(
            resolved_query=resolved_query,
            tasks=tasks[:6],
            unavailable_tasks=unavailable_tasks,
        )
        _set_span_attributes(
            available=",".join(allowed),
            selected=",".join(plan.actions) or "none",
            unavailable=",".join(
                dict.fromkeys(task.action for task in unavailable_tasks)
            )
            or "none",
            strict=str(bool(settings.STRICT_ROUTER_ENABLED)).lower(),
        )
        if unavailable_tasks:
            logger.info(
                "IntentRouter identified unavailable specialist(s): %s (available: %s)",
                ", ".join(
                    dict.fromkeys(task.action for task in unavailable_tasks)
                ),
                ", ".join(allowed),
            )
        return plan

    @staticmethod
    def _apply_mailbox_source_policy(
        query: str,
        resolved_query: str,
        request: OrchestratorInput,
        allowed: list[str],
        tasks: list[SubTask],
        unavailable_tasks: list[SubTask],
    ) -> tuple[list[SubTask], list[SubTask]]:
        """Keep clear mailbox requests on Workspace even if the router misclassifies them."""
        mailbox_query = query.strip()
        normalized_query = re.sub(r"[\s!?.,]+", " ", mailbox_query.casefold()).strip()
        explicit_mailbox_request = bool(
            _MAILBOX_SOURCE.search(mailbox_query)
            and _MAILBOX_OPERATION.search(mailbox_query)
            and not _DOCUMENT_SOURCE.search(mailbox_query)
        )
        if not explicit_mailbox_request and normalized_query in _CONTEXTUAL_RETRY:
            previous_user_request = next(
                (
                    str(message.content).strip()
                    for message in reversed(request.history)
                    if str(message.role).lower().endswith("user")
                    and str(message.content).strip()
                ),
                "",
            )
            if (
                _MAILBOX_SOURCE.search(previous_user_request)
                and _MAILBOX_OPERATION.search(previous_user_request)
                and not _DOCUMENT_SOURCE.search(previous_user_request)
            ):
                mailbox_query = previous_user_request
                explicit_mailbox_request = True

        if not explicit_mailbox_request:
            return tasks, unavailable_tasks

        workspace_task = SubTask(
            goal_id=0,
            action="workspace",
            sub_query=mailbox_query,
            reason="The user asked to search or read their mailbox.",
        )
        # For a mailbox-only request, discard search specialists the model may
        # have selected as substitutes. In a mixed request, preserve separately
        # requested document/web work while adding the required mailbox source.
        has_separate_document_source = bool(_DOCUMENT_SOURCE.search(query))
        if not has_separate_document_source:
            tasks = [
                task
                for task in tasks
                if task.action not in {"document_search", "web_search", "workspace"}
            ]
            unavailable_tasks = [
                task
                for task in unavailable_tasks
                if task.action not in {"document_search", "web_search", "workspace"}
            ]
        else:
            tasks = [task for task in tasks if task.action != "workspace"]
            unavailable_tasks = [
                task for task in unavailable_tasks if task.action != "workspace"
            ]

        if "workspace" in allowed:
            tasks.insert(0, workspace_task)
        else:
            unavailable_tasks.insert(0, workspace_task)
        return tasks, unavailable_tasks

    @staticmethod
    def _apply_legacy_overrides(
        query: str,
        request: OrchestratorInput,
        allowed: list[str],
        tasks: list[SubTask],
    ) -> list[SubTask]:
        """Retain the old keyword heuristics when the strict router is disabled."""
        needed: list[str] = []
        if "write_markdown" in allowed and re.search(
            r"\b(markdown|\.md)\b", query, re.IGNORECASE
        ):
            needed.append("write_markdown")
        if request.attachments:
            needed.append("read_files")
        existing = {task.action for task in tasks}
        tasks.extend(
            SubTask(goal_id=0, action=action, sub_query=query)  # type: ignore[arg-type]
            for action in needed
            if action not in existing
        )
        return tasks


class QueryRewriter:
    """Resolve references in the current request before intent classification."""

    def __init__(self, agent_factory: AgentFactory) -> None:
        self.agent_factory = agent_factory

    async def rewrite(self, query: str, request: OrchestratorInput) -> str:
        config = settings.llm_query_rewrite
        prompt = config.user_prompt.format(
            today=datetime.now().strftime("%Y-%m-%d (%B %Y)"),
            catalog=", ".join(request.document_catalog[:20]) or "(none)",
            attachments=", ".join(
                name
                for name in (
                    getattr(attachment, "filename", "")
                    for attachment in request.attachments
                )
                if name
            )
            or "(none)",
            workspace=", ".join(request.workspace_files or {}) or "(none)",
            query=query.strip(),
        )
        agent_name = (
            SkillRegistry.get(config.skill).agent_name
            if config.skill
            else "QueryRewriter"
        )
        agent: Agent = self.agent_factory.build(
            config,
            result_type=QueryRewriteResult,
            name=agent_name,
            system_prompt=config.system_prompt,
        )
        message_history = to_pydantic_ai_messages(request.history[-8:]) or None
        model_started = time.perf_counter()
        logger.info("chat_pipeline stage_start=query_rewriter_model")
        result = await self.agent_factory.run_agent(
            agent,
            prompt,
            label="QueryRewriter",
            message_history=message_history,
        )
        logger.info(
            "chat_pipeline stage_done=query_rewriter_model elapsed_ms=%.1f",
            (time.perf_counter() - model_started) * 1000,
        )
        output: Any = self.agent_factory.output(result)
        rewritten_query = str(getattr(output, "rewritten_query", "") or "").strip()
        return rewritten_query or query.strip()
