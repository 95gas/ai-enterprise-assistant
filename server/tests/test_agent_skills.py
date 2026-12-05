import re
from typing import get_args

import pytest

from config.settings import Settings
from src.features.rag.chat.agents.planner import Action, _filter_examples
from src.features.rag.chat.agents.skills import SkillRegistry, render_skill_template
from src.features.rag.chat.agents.skills.registry import _SKILLS_DIR, _parse_skill


def test_skill_registry_discovers_skills_and_router_descriptions():
    skills = [
        path
        for path in _SKILLS_DIR.iterdir()
        if path.is_dir() and (path / "SKILL.md").is_file()
    ]
    assert len(skills) == 11

    descriptions = SkillRegistry.router_descriptions()
    assert set(descriptions) == set(get_args(Action))
    assert descriptions == {
        "document_search": (
            "Search authorized internal documents: policies, regulations, contracts, "
            "manuals, playbooks, reports, spreadsheets, benchmarks, inventory and "
            "follow-up questions about facts discussed earlier. Prefer it for factual "
            "questions unless the answer is clearly time-sensitive."
        ),
        "web_search": (
            "Search the live public web: today's news/weather/prices/status and other "
            "time-sensitive or external facts an internal knowledge base would not "
            "contain. Combine with document_search only when both are needed."
        ),
        "read_files": (
            "Read and summarize the files attached to this turn, but only when the "
            "user asks to read, analyze or use their contents. Never select it merely "
            "because a file is attached."
        ),
        "write_markdown": (
            "Create a downloadable .md file. Only select it when the user asks for a "
            "file; mentioning Markdown as a topic is not a file request."
        ),
        "code": (
            "Generate, review, debug or run code. Execution still requires the user's "
            "approval and is handled separately."
        ),
        "workspace": (
            "Use the connected Google Workspace account for Gmail, Drive, Calendar, "
            "Docs, Sheets, Slides, Forms, Tasks, Contacts, Chat, Search, and Apps Script. "
            "Only select for explicit Workspace requests; email-body reads and all "
            "mutations require user approval."
        ),
        "filesystem": (
            "Read and search only the local files and folders explicitly allowed in the "
            "user's Settings. Choose read-only tools automatically. File writes, edits, "
            "directory creation, and moves always require explicit user approval."
        ),
    }
    assert SkillRegistry.get("intent-router").examples.startswith("Examples:")


def test_skill_frontmatter_must_match_directory_and_have_agent_name(tmp_path):
    skill_dir = tmp_path / "example-skill"
    skill_dir.mkdir()
    path = skill_dir / "SKILL.md"
    path.write_text(
        "---\nname: wrong-name\ndescription: Example\nmetadata:\n  agent_name: Example\n---\nPrompt",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="names must match"):
        _parse_skill(skill_dir)

    path.write_text(
        "---\nname: example-skill\ndescription: Example\nmetadata: {}\n---\nPrompt",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="metadata.agent_name"):
        _parse_skill(skill_dir)


def test_missing_skills_raise_explicit_file_errors(tmp_path):
    missing_entrypoint = tmp_path / "missing-entrypoint"
    missing_entrypoint.mkdir()
    with pytest.raises(FileNotFoundError, match="is missing .*SKILL.md"):
        _parse_skill(missing_entrypoint)
    with pytest.raises(FileNotFoundError, match="Agent skill 'not-a-skill'"):
        SkillRegistry.get("not-a-skill")


def test_skill_references_are_loaded_and_json_braces_are_preserved():
    skill = SkillRegistry.get("intent-router")
    assert '{"action": "document_search"' in skill.examples
    prompt = render_skill_template(
        'Sample: {"action": "document_search"}; catalog={catalog}',
        catalog="tool list",
    )
    assert prompt == 'Sample: {"action": "document_search"}; catalog=tool list'


def test_router_examples_filter_single_brace_json_for_unavailable_actions():
    examples = SkillRegistry.get("intent-router").examples
    filtered = _filter_examples(examples, ["web_search"])
    assert '"action": "web_search"' in filtered
    assert '"action": "document_search"' not in filtered
    assert '"action": "read_files"' not in filtered
    assert 'User: "Hi there!" -> tasks: []' in filtered


def test_settings_resolve_system_prompts_from_skill_files():
    configured = Settings()
    for field_name in (
        "llm_chat_name",
        "llm_intent",
        "llm_searchweb",
        "llm_searchdocs",
        "llm_readfiles",
        "llm_vision",
        "llm_markdown",
        "llm_code",
        "llm_synthesis",
        "llm_workspace",
        "llm_filesystem",
    ):
        config = getattr(configured, field_name)
        skill = SkillRegistry.get(config.skill)
        assert config.system_prompt == skill.system_prompt


def test_skill_template_reports_missing_variables():
    with pytest.raises(
        KeyError, match=re.escape("Missing template variable '{catalog}'")
    ):
        render_skill_template("Tools: {catalog}")


def test_every_routed_action_has_exactly_one_skill():
    skills = SkillRegistry.router_descriptions()
    assert set(skills) == set(get_args(Action))
    assert len(skills) == len(set(skills))
