import re
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field
from pydantic_ai import Agent

from config.settings import SettingsManager
from src.features.rag.chat.agents.deps import OrchestratorDeps, OrchestratorInput
from src.features.rag.chat.shared.agent_runtime.llm_factory import AgentFactory
from src.shared.models.messages import ChatMessage
from src.shared.models.pydantic_ai_adapter import to_pydantic_ai_messages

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
    sub_query: str = Field(default="", description="A self-contained specialist query.")


class IntentPlan(BaseModel):
    tasks: list[SubTask] = Field(default_factory=list)
    actions: list[Action] = Field(default_factory=list)
    search_query: str = ""


class IntentPlanner:
    def __init__(self, agent_factory: AgentFactory) -> None:
        """Create a planner backed by the shared agent factory."""
        self.agent_factory = agent_factory

    async def plan(
        self, query: str, request: OrchestratorInput, deps: OrchestratorDeps
    ) -> IntentPlan:
        """Plan permitted specialist tasks and fill in missing task queries."""
        config = settings.llm_intent
        agent: Agent = self.agent_factory.build(
            config,
            result_type=IntentPlan,
            name="IntentRouter",
        )
        history = request.history[-6:]
        history_text = "\n".join(
            f"{message.role}: {message.content}" for message in history
        )
        today = datetime.now().strftime("%Y-%m-%d (%B %Y)")
        planner_query = (
            f"[Reference date: {today}. Decompose multi-part questions into "
            "independent subtasks, resolve references using history, and route "
            "public facts to web_search and authorized knowledge-base facts to "
            f"document_search.]\n{query}"
        )
        result = await self.agent_factory.run_agent(
            agent,
            config.user_prompt.format(
                history=history_text or "(none)", query=planner_query
            ),
            label="IntentRouter",
            message_history=to_pydantic_ai_messages(history) or None,
        )
        plan = result.data
        allowed = {"write_markdown", "code"}
        if deps.web_search is not None:
            allowed.add("web_search")
        if deps.doc_search is not None:
            allowed.add("document_search")
        if request.attachments:
            allowed.add("read_files")

        fallback_query = plan.search_query.strip() or self.contextualize_query(
            query, history
        )
        valid_tasks = [
            SubTask(
                action=task.action,
                sub_query=self.ensure_entity_context(
                    task.sub_query.strip() or fallback_query, history
                ),
            )
            for task in plan.tasks
            if task.action in allowed
        ]
        requested = [action for action in plan.actions if action in allowed]
        requested.extend(task.action for task in valid_tasks)
        if "write_markdown" in allowed and re.search(
            r"\b(markdown|\.md)\b", query, re.IGNORECASE
        ):
            requested.append("write_markdown")
        if request.attachments:
            requested.append("read_files")

        actions = list(dict.fromkeys(requested))
        existing_actions = {task.action for task in valid_tasks}
        valid_tasks.extend(
            SubTask(action=action, sub_query=fallback_query)
            for action in actions
            if action not in existing_actions
        )
        plan.tasks = valid_tasks[:6]
        plan.actions = actions
        return plan

    @staticmethod
    def contextualize_query(query: str, history: list[ChatMessage]) -> str:
        """Resolve short or referential user queries against recent history."""
        clean = query.strip()
        prior_messages = [
            str(message.content or "").strip()
            for message in history
            if str(getattr(message, "role", "")).lower() in ("user", "messagerole.user")
            and str(message.content or "").strip()
        ]
        if not prior_messages:
            return clean
        is_short = len(clean.split()) <= 8
        is_reference = bool(
            re.match(
                r"^(no\b|non\b|intendo|scusa|anzi|e\b|ma\b|what about|and\b)",
                clean,
                re.IGNORECASE,
            )
            or re.search(
                r"\b(l'azienda|la società|il fondatore|the company|it|its|they|their|questo|questa)\b",
                clean,
                re.IGNORECASE,
            )
        )
        return (
            f"{' | '.join(prior_messages[-2:])} — {clean}"
            if is_short or is_reference
            else clean
        )

    @staticmethod
    def ensure_entity_context(sub_query: str, history: list[ChatMessage]) -> str:
        """Add recent entities when a sub-query lacks enough identifying context."""
        if not history or re.search(r"(?<!^)\b[A-Z][a-zA-Z0-9]{2,}\b", sub_query):
            return sub_query
        prior_messages = [
            str(message.content or "").strip()
            for message in history
            if str(getattr(message, "role", "")).lower() in ("user", "messagerole.user")
            and str(message.content or "").strip()
        ]
        entities = list(
            dict.fromkeys(
                re.findall(r"\b[A-Z][a-zA-Z0-9]{2,}\b", " ".join(prior_messages[-2:]))
            )
        )
        return f"{sub_query} ({' '.join(entities)})" if entities else sub_query
