from src.agents.skills.registry import SkillRegistry


def test_router_prompt_distinguishes_google_web_search_from_workspace():
    router = SkillRegistry.get("intent-router")
    examples = router.examples

    assert '"Google search"' in router.system_prompt
    assert "must not be routed to `workspace`" in router.system_prompt
    assert '"Just do a Google search' in router.system_prompt
    assert '"action": "web_search"' in examples
    assert '"Search my Gmail' in examples
    assert '"action": "workspace"' in examples
