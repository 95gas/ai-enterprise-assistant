import re
import uuid
from datetime import datetime
from typing import Any, Dict, Literal

from pydantic import BaseModel, Field
from pydantic_ai import Agent

from config.settings import LLMConfig, SettingsManager
from src.features.chat.components.attachments import ChatAttachment
from src.features.chat.workflows.runtime import Context, StartEvent
from src.shared.models.messages import ChatMessage
from src.shared.models.pydantic_ai_adapter import (
    build_pydantic_ai_model,
    to_pydantic_ai_messages,
)

settings = SettingsManager.get_instance().get_settings()

Action = Literal[
    "web_search",
    "document_search",
    "read_files",
    "write_markdown",
    "code",
]


class SubTask(BaseModel):
    action: Action
    sub_query: str = Field(
        default="",
        description=(
            "Self-contained query tailored for this specialist. Resolve entity names "
            "and implicit references using conversation history."
        ),
    )


class IntentPlan(BaseModel):
    tasks: list[SubTask] = Field(
        default_factory=list,
        description="Decomposed sub-tasks for answering the request.",
    )
    actions: list[Action] = Field(default_factory=list)
    search_query: str = ""


class PlanningMixin:
    def _build_agent(self, llm_config: LLMConfig, **agent_options):
        config = llm_config
        configured_name = config.model_name
        provider = config.provider
        if ":" in configured_name:
            model_provider, configured_name = configured_name.split(":", 1)
            provider = provider or model_provider
        provider = provider or self._provider

        model_settings: Dict[str, Any] = {
            "temperature": config.temperature,
            "max_tokens": config.max_tokens,
        }
        if (provider or "").lower() == "openrouter":
            extra_body: Dict[str, Any] = {"usage": {"include": True}}
            reasoning = config.get_reasoning_config()
            if reasoning is not None:
                extra_body["reasoning"] = reasoning
            model_settings["extra_body"] = extra_body

        model_builder = getattr(self, "build_pydantic_ai_model", build_pydantic_ai_model)
        agent_options["model"] = model_builder(
            self._llm,
            provider=provider,
            model_name=configured_name,
        )
        agent_options["model_settings"] = model_settings
        agent_options.setdefault("system_prompt", config.system_prompt)
        agent_class = getattr(self, "Agent", Agent)
        return agent_class(**agent_options)

    async def _plan(
        self,
        ctx: Context,
        query: str,
        history: list[ChatMessage],
        attachments: list[ChatAttachment],
        ev: StartEvent,
    ) -> IntentPlan:
        agent = self._build_agent(
            llm_config=settings.llm_intent,
            result_type=IntentPlan,
            name="IntentRouter",
        )
        today_str = datetime.now().strftime("%Y-%m-%d (%B %Y)")
        history_text = "\n".join(
            f"{message.role}: {message.content}" for message in history[-6:]
        )
        planner_query = (
            f"[Reference Date (use ONLY if the user's intent involves a date, relative timeframe "
            f"like 'today'/'this month'/'questo mese', or time-sensitive state like 'latest'/'current'): "
            f"{today_str}. Do NOT add dates to `sub_query` for timeless or general queries.\n"
            f"Routing & Query Rewriting Rules:\n"
            f"1. Decompose multi-part or comparative questions into 2-4 independent SubTasks in `tasks` "
            f"(or 1 SubTask for simple queries).\n"
            f"2. ALWAYS resolve pronouns, implicit subjects ('the company', 'l'azienda', 'il fondatore'), "
            f"and user corrections ('No, intendo...', 'No, dicembre') using conversation history.\n"
            f"3. Route public facts to `web_search`. Use `document_search` only for authorized knowledge-base documents.\n"
            f"4. Use `site:` operators when targeting a specific website.]\n{query}"
        )
        result = await agent.run(
            settings.llm_intent.user_prompt.format(
                history=history_text or "(none)",
                query=planner_query,
            ),
            message_history=to_pydantic_ai_messages(history[-6:]) or None,
        )
        plan = result.data
        allowed = {
            "web_search",
            "document_search",
            "read_files",
            "write_markdown",
            "code",
        }
        if not getattr(ev, "web_search", False):
            allowed.discard("web_search")
        if not getattr(ev, "doc_search", False):
            allowed.discard("document_search")
        if not attachments:
            allowed.discard("read_files")

        fallback_q = plan.search_query.strip() or self._contextualize_query(
            query, history
        )
        valid_tasks = [
            SubTask(
                action=task.action,
                sub_query=self._ensure_entity_context(
                    task.sub_query.strip() or fallback_q, history
                ),
            )
            for task in plan.tasks
            if task.action in allowed
        ]
        requested = list(plan.actions) + [task.action for task in valid_tasks]
        if re.search(r"\b(markdown|\.md)\b", query, re.I):
            requested.append("write_markdown")
        if re.search(
            r"\b(code|python|javascript|typescript|script|function|program)\b",
            query,
            re.I,
        ) and re.search(
            r"\b(write|create|generate|test|run|execute|debug|fix|review)\b",
            query,
            re.I,
        ):
            requested.append("code")
        if getattr(ev, "web_search", False) and re.search(
            r"\b(web|internet|online|current|latest|recent|today|weather|founder|founders|ceo|company|founded|who is|what is|chi è|chi sono|cos'è|cosa fa|fondatore|fondatori|fondato|azienda|società|questo mese|dicembre)\b",
            query,
            re.I,
        ):
            requested.append("web_search")
        if attachments:
            requested.append("read_files")

        deduped_actions = list(
            dict.fromkeys(action for action in requested if action in allowed)
        )
        existing_task_actions = {task.action for task in valid_tasks}
        for action in deduped_actions:
            if action not in existing_task_actions:
                valid_tasks.append(SubTask(action=action, sub_query=fallback_q))

        plan.tasks = valid_tasks[:6]
        plan.actions = deduped_actions
        task_summary = ", ".join(f"{t.action}({t.sub_query[:35]})" for t in plan.tasks)
        self._progress(
            ctx,
            str(uuid.uuid4()),
            "complete",
            "reasoning",
            "Reasoning",
            "Selected: " + (task_summary if task_summary else "direct answer"),
        )
        return plan

    @staticmethod
    def _contextualize_query(query: str, history: list[ChatMessage]) -> str:
        clean = query.strip()
        if not history:
            return clean
        prior_user_msgs = [
            str(m.content or "").strip()
            for m in history
            if str(getattr(m, "role", "")).lower() in ("user", "messagerole.user")
            and str(m.content or "").strip()
        ]
        if not prior_user_msgs:
            return clean
        is_short = len(clean.split()) <= 8
        is_correction_or_anaphora = bool(
            re.match(
                r"^(no\b|non\b|intendo|scusa|anzi|e\b|ma\b|what about|and\b|no,)",
                clean,
                re.I,
            )
            or re.search(
                r"\b(l'azienda|la società|il fondatore|i fondatori|the company|it|its|they|their|questo|questa|quello)\b",
                clean,
                re.I,
            )
        )
        if is_short or is_correction_or_anaphora:
            return f"{' | '.join(prior_user_msgs[-2:])} — {clean}"
        return clean

    @staticmethod
    def _ensure_entity_context(sub_query: str, history: list[ChatMessage]) -> str:
        if not history:
            return sub_query
        if re.search(r"(?<!^)\b[A-Z][a-zA-Z0-9]{2,}\b", sub_query):
            return sub_query
        prior_user_msgs = [
            str(m.content or "").strip()
            for m in history
            if str(getattr(m, "role", "")).lower() in ("user", "messagerole.user")
            and str(m.content or "").strip()
        ]
        if prior_user_msgs:
            recent_text = " ".join(prior_user_msgs[-2:])
            entities = list(
                dict.fromkeys(re.findall(r"\b[A-Z][a-zA-Z0-9]{2,}\b", recent_text))
            )
            if entities:
                return f"{sub_query} ({' '.join(entities)})"
        return sub_query
