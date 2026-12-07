import asyncio
from types import SimpleNamespace

from src.shared.models.messages import ChatMessage, MessageRole

from src.agents.deps import OrchestratorInput
from src.agents.planner import (
    IntentPlanner,
    build_router_plan_type,
    filter_unavailable_tasks,
)


def test_router_schema_can_preserve_an_unavailable_intended_source():
    result_type = build_router_plan_type()

    plan = result_type.model_validate(
        {
            "tasks": [
                {
                    "goal_id": 1,
                    "action": "workspace",
                    "sub_query": "Find the latest received email in my mailbox.",
                    "reason": "The request is about the mailbox.",
                }
            ],
        }
    )

    assert plan.tasks[0].action == "workspace"


def test_short_acknowledgement_with_history_skips_small_talk_fast_path():
    request = OrchestratorInput(
        query="ok",
        history=[
            ChatMessage(
                role=MessageRole.USER, content="Find the latest email I received."
            ),
            ChatMessage(
                role=MessageRole.ASSISTANT, content="Workspace is unavailable."
            ),
        ],
    )

    assert not IntentPlanner.is_small_talk(request.query, request)


def test_unavailable_source_is_not_executable_or_rewritten_as_another_source():
    raw_tasks = [
        SimpleNamespace(
            goal_id=1,
            action="workspace",
            sub_query="Find the latest received email in my mailbox.",
            reason="Continue the prior mailbox request.",
        ),
        SimpleNamespace(
            goal_id=1,
            action="document_search",
            sub_query="Search documents for the latest received email.",
            reason="Model proposed an alternate source for the same goal.",
        ),
    ]

    available, unavailable = filter_unavailable_tasks(
        raw_tasks,
        allowed=["document_search", "web_search"],
        fallback_query="Find the latest email I received.",
    )

    assert available == []
    assert [task.action for task in unavailable] == ["workspace"]
    assert unavailable[0].sub_query == "Find the latest received email in my mailbox."


def test_explicitly_independent_tasks_remain_separate():
    raw_tasks = [
        SimpleNamespace(
            goal_id=1,
            action="workspace",
            sub_query="Find the latest received email in my mailbox.",
            reason="Mailbox request.",
        ),
        SimpleNamespace(
            goal_id=1,
            action="document_search",
            sub_query="Search documents for the latest received email.",
            reason="Alternate source for the same goal; must be suppressed.",
        ),
        SimpleNamespace(
            goal_id=2,
            action="document_search",
            sub_query="Find the HR policy in internal documents.",
            reason="The user separately asked for the policy.",
        ),
    ]

    available, unavailable = filter_unavailable_tasks(
        raw_tasks,
        allowed=["document_search"],
        fallback_query="Find the latest email and compare it with the HR policy.",
    )

    assert [task.sub_query for task in available] == [
        "Find the HR policy in internal documents."
    ]
    assert [task.action for task in unavailable] == ["workspace"]


def test_planner_passes_recent_history_and_retains_unavailable_intent():
    class FakeFactory:
        def build(self, _config, **options):
            self.system_prompt = options["system_prompt"]
            return object()

        async def run_agent(self, _agent, _prompt, **options):
            label = options["label"]
            if label == "QueryRewriter":
                self.calls = getattr(self, "calls", []) + [label]
                self.rewrite_history = options["message_history"]
                return SimpleNamespace(
                    rewritten_query="Find the latest email I received."
                )
            self.calls = getattr(self, "calls", []) + [label]
            self.router_prompt = _prompt
            self.router_history = options.get("message_history")
            return SimpleNamespace(
                tasks=[
                    SimpleNamespace(
                        goal_id=1,
                        action="workspace",
                        sub_query="Find the latest received email in my mailbox.",
                        reason="Continue the prior mailbox request.",
                    )
                ],
            )

        @staticmethod
        def output(result):
            return result

    factory = FakeFactory()
    planner = IntentPlanner(factory)
    request = OrchestratorInput(
        query="riprova",
        history=[
            ChatMessage(
                role=MessageRole.USER, content="Qual è l'ultima email che ho ricevuto?"
            ),
            ChatMessage(
                role=MessageRole.ASSISTANT,
                content="Google Workspace non è disponibile in questa chat.",
            ),
        ],
    )
    deps = SimpleNamespace(
        doc_search=object(),
        web_search=None,
        workspace_mcp=None,
        filesystem=None,
    )

    plan = asyncio.run(planner.plan(request.query, request, deps))

    assert factory.rewrite_history
    assert factory.router_history is None
    assert factory.calls == ["QueryRewriter", "IntentRouter"]
    assert "Find the latest email I received." in factory.router_prompt
    assert "Specialists unavailable in this turn" in factory.system_prompt
    assert "Do not add a substitute specialist" in factory.system_prompt
    assert plan.resolved_query == "Find the latest email I received."
    assert plan.tasks == []
    assert [task.action for task in plan.unavailable_tasks] == ["workspace"]


def test_latest_received_email_in_italian_is_forced_to_workspace():
    class MisroutingFactory:
        def build(self, _config, **_options):
            return object()

        async def run_agent(self, _agent, _prompt, **_options):
            if _options["label"] == "QueryRewriter":
                return SimpleNamespace(
                    rewritten_query="Find the latest email I received."
                )
            return SimpleNamespace(
                tasks=[
                    SimpleNamespace(
                        goal_id=1,
                        action="document_search",
                        sub_query="Search internal documents for the latest email.",
                        reason="The model selected the wrong source.",
                    )
                ],
            )

        @staticmethod
        def output(result):
            return result

    query = "qual è l'ultima email che ho ricevuto?"
    request = OrchestratorInput(query=query)
    deps = SimpleNamespace(
        doc_search=object(),
        web_search=None,
        workspace_mcp=object(),
        filesystem=None,
    )

    plan = asyncio.run(IntentPlanner(MisroutingFactory()).plan(query, request, deps))

    assert [task.action for task in plan.tasks] == ["workspace"]
    assert plan.tasks[0].sub_query == query
