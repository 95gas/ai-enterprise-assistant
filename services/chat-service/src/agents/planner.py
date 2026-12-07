import logging
import re
import time
from collections.abc import Sequence
from datetime import datetime
from typing import Any, Literal

from config.settings import SettingsManager
from pydantic import BaseModel, Field, create_model
from pydantic_ai import Agent

from .local_filesystem_routing import should_force_local_filesystem
from src.features.rag.chat.agents.deps import OrchestratorDeps, OrchestratorInput
from src.features.rag.chat.agents.skills.registry import (
    SkillRegistry,
    render_skill_template,
)
from src.features.rag.chat.shared.agent_runtime.llm_factory import AgentFactory
from src.shared.models.pydantic_ai_adapter import to_pydantic_ai_messages

settings = SettingsManager.get_instance().get_settings()
logger = logging.getLogger(__name__)

Action = Literal[
    "web_search",
    "document_search",
    "read_files",
    "write_markdown",
    "code",
    "workspace",
    "filesystem",
]

# Descriptions are injected only for tools available in this turn.
SPECIALIST_DESCRIPTIONS: dict[str, str] = SkillRegistry.router_descriptions()


class SubTask(BaseModel):
    action: Action = Field(
        description="Available specialist that must handle this subtask."
    )
    sub_query: str = Field(
        description=(
            "Self-contained, keyword-rich instruction for the specialist. Resolve "
            "pronouns and references from the conversation history."
        )
    )
    reason: str = Field(
        default="",
        description="One short clause explaining why this specialist is required.",
    )


class IntentPlan(BaseModel):
    tasks: list[SubTask] = Field(
        default_factory=list,
        description=(
            "Specialist subtasks to execute. Empty only for greetings, small talk "
            "or requests that are fully self-contained in the user's message."
        ),
    )

    @property
    def actions(self) -> list[str]:
        """Return the selected actions in stable first-use order."""
        return list(dict.fromkeys(task.action for task in self.tasks))


def build_router_plan_type(allowed: Sequence[str]) -> type[BaseModel]:
    """Build a Pydantic result type that can only select available specialists."""
    action_type = Literal[tuple(allowed)] if allowed else Literal["none"]
    sub_task_type = create_model(
        "RouterSubTask",
        action=(
            action_type,
            Field(description="One of the available specialists listed in the prompt."),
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
            Field(default_factory=list, description="Specialist tasks for this turn."),
        ),
    )


def _filter_examples(examples: str, allowed: Sequence[str]) -> str:
    """Drop few-shot examples that require a specialist unavailable this turn."""
    unavailable = [
        action for action in SPECIALIST_DESCRIPTIONS if action not in allowed
    ]
    kept: list[str] = []
    for line in examples.splitlines():
        if line.lstrip().startswith("User:") and "tasks:" in line:
            tasks_part = line.split("tasks:", 1)[1]
            if any(action in tasks_part for action in unavailable):
                continue
        kept.append(line)
    return "\n".join(kept).strip()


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
        if request.attachments or request.workspace_files or request.provided_sources:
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
        """Plan self-contained specialist tasks using a per-turn strict schema."""
        config = settings.llm_intent
        allowed = self.available_actions(query, request, deps)
        if not allowed:
            logger.warning("No specialists are available for this turn.")
            return IntentPlan()

        descriptions = "\n".join(
            f"- {action}: {SPECIALIST_DESCRIPTIONS[action]}" for action in allowed
        )
        system_prompt = render_skill_template(
            config.system_prompt,
            available=", ".join(allowed),
            descriptions=descriptions,
            examples=_filter_examples(
                getattr(config, "examples", "") or "(none)", allowed
            ),
        )
        planner_query = query.strip()
        history = list(request.history or [])
        user_prompt = config.user_prompt.format(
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
            query=planner_query,
        )

        result_type = build_router_plan_type(allowed)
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
        message_history = to_pydantic_ai_messages(history[-8:]) or None
        model_started = time.perf_counter()
        logger.info("chat_pipeline stage_start=intent_router_model")
        result = await self.agent_factory.run_agent(
            agent,
            user_prompt,
            label="IntentRouter",
            message_history=message_history,
        )
        logger.info(
            "chat_pipeline stage_done=intent_router_model elapsed_ms=%.1f",
            (time.perf_counter() - model_started) * 1000,
        )
        raw_plan: Any = self.agent_factory.output(result)
        raw_tasks = list(getattr(raw_plan, "tasks", None) or [])

        dropped: list[str] = []
        tasks: list[SubTask] = []
        seen: set[str] = set()
        for task in raw_tasks:
            action = str(getattr(task, "action", ""))
            if action not in allowed:
                dropped.append(action)
                continue
            if action in seen:
                continue
            seen.add(action)
            sub_query = str(getattr(task, "sub_query", "")).strip() or planner_query
            tasks.append(
                SubTask(
                    action=action,  # type: ignore[arg-type]
                    sub_query=sub_query,
                    reason=str(getattr(task, "reason", "") or "").strip(),
                )
            )

        if not settings.STRICT_ROUTER_ENABLED:
            tasks = self._apply_legacy_overrides(planner_query, request, allowed, tasks)

        if should_force_local_filesystem(
            planner_query, allowed, [task.action for task in tasks]
        ):
            # Put the required task first so it survives the six-task limit.
            tasks.insert(
                0,
                SubTask(
                    action="filesystem",
                    sub_query=planner_query,
                    reason=(
                        "The user explicitly requested a search or read of local files."
                    ),
                ),
            )

        plan = IntentPlan(tasks=tasks[:6])
        _set_span_attributes(
            available=",".join(allowed),
            selected=",".join(plan.actions) or "none",
            dropped=",".join(dict.fromkeys(dropped)) or "none",
            strict=str(bool(settings.STRICT_ROUTER_ENABLED)).lower(),
        )
        if dropped:
            logger.info(
                "IntentRouter dropped unavailable specialist(s): %s (allowed: %s)",
                ", ".join(dropped),
                ", ".join(allowed),
            )
        return plan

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
            SubTask(action=action, sub_query=query)  # type: ignore[arg-type]
            for action in needed
            if action not in existing
        )
        return tasks
