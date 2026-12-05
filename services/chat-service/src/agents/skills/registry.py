"""Load and render the chat agents' self-contained skills."""

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

_SKILLS_DIR = Path(__file__).resolve().parent
_PLACEHOLDER_RE = re.compile(r"\{([a-z][a-z0-9_]*)\}")
_SKILL_NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


def render_skill_template(template: str, **variables: str) -> str:
    """Replace known snake_case placeholders while leaving JSON braces intact."""

    def _replace(match: re.Match[str]) -> str:
        key = match.group(1)
        if key not in variables:
            raise KeyError(f"Missing template variable '{{{key}}}' for skill prompt.")
        return variables[key]

    return _PLACEHOLDER_RE.sub(_replace, template)


@dataclass(frozen=True)
class AgentSkill:
    """Validated metadata and prompt content for one agent skill."""

    name: str
    description: str
    agent_name: str
    system_prompt: str
    examples: str = ""
    router_action: str | None = None

    def render(self, **variables: str) -> str:
        """Render this skill's prompt using its supported runtime variables."""
        return render_skill_template(self.system_prompt, **variables)


def _parse_skill(skill_dir: Path) -> AgentSkill:
    """Read and validate a skill directory and its SKILL.md entrypoint."""
    skill_path = skill_dir / "SKILL.md"
    if not skill_path.is_file():
        raise FileNotFoundError(f"Skill '{skill_dir.name}' is missing {skill_path}.")

    content = skill_path.read_text(encoding="utf-8")
    if not content.startswith("---\n"):
        raise ValueError(f"Skill '{skill_dir.name}' must start with YAML frontmatter.")
    closing = content.find("\n---\n", 4)
    if closing < 0:
        raise ValueError(f"Skill '{skill_dir.name}' has unterminated YAML frontmatter.")

    try:
        metadata: Any = yaml.safe_load(content[4:closing])
    except yaml.YAMLError as exc:
        raise ValueError(
            f"Skill '{skill_dir.name}' has invalid YAML frontmatter: {exc}"
        ) from exc
    if not isinstance(metadata, dict):
        raise TypeError(f"Skill '{skill_dir.name}' frontmatter must be a mapping.")

    name = metadata.get("name")
    description = metadata.get("description")
    skill_metadata = metadata.get("metadata", {})
    if not isinstance(skill_metadata, dict):
        raise TypeError(f"Skill '{skill_dir.name}' metadata must be a mapping.")
    agent_name = skill_metadata.get("agent_name")
    router_action = skill_metadata.get("router_action")

    if not _SKILL_NAME_RE.fullmatch(skill_dir.name):
        raise ValueError(
            f"Skill directory '{skill_dir.name}' must use lowercase letters, "
            "digits, and hyphens."
        )
    if name != skill_dir.name:
        raise ValueError(
            f"Skill directory '{skill_dir.name}' has frontmatter name {name!r}; "
            "the names must match."
        )
    if not isinstance(description, str) or not description.strip():
        raise ValueError(f"Skill '{skill_dir.name}' needs a non-empty description.")
    if not isinstance(agent_name, str) or not agent_name.strip():
        raise ValueError(f"Skill '{skill_dir.name}' needs metadata.agent_name.")
    if router_action is not None and (
        not isinstance(router_action, str) or not router_action.strip()
    ):
        raise ValueError(
            f"Skill '{skill_dir.name}' metadata.router_action must be a non-empty string."
        )

    examples_path = skill_dir / "references" / "examples.md"
    examples = (
        examples_path.read_text(encoding="utf-8") if examples_path.is_file() else ""
    )
    return AgentSkill(
        name=name,
        description=description.strip(),
        agent_name=agent_name.strip(),
        system_prompt=content[closing + len("\n---\n") :].strip(),
        examples=examples,
        router_action=router_action,
    )


@lru_cache(maxsize=1)
def _load_skills() -> dict[str, AgentSkill]:
    """Discover and cache all immediate skill directories on first access."""
    skills: dict[str, AgentSkill] = {}
    for skill_dir in sorted(_SKILLS_DIR.iterdir()):
        if skill_dir.is_dir() and (skill_dir / "SKILL.md").exists():
            skills[skill_dir.name] = _parse_skill(skill_dir)
    return skills


class SkillRegistry:
    """Thread-safe, cached skill lookup helpers."""

    @staticmethod
    def get(skill_name: str) -> AgentSkill:
        """Return a skill by directory name with a clear missing-skill error."""
        if not _SKILL_NAME_RE.fullmatch(skill_name):
            raise ValueError(f"Invalid agent skill name: {skill_name!r}.")
        skills = _load_skills()
        if skill_name in skills:
            return skills[skill_name]
        skill_dir = _SKILLS_DIR / skill_name
        if skill_dir.is_dir():
            return _parse_skill(skill_dir)
        raise FileNotFoundError(
            f"Agent skill '{skill_name}' was not found under {_SKILLS_DIR}."
        )

    @staticmethod
    def router_descriptions() -> dict[str, str]:
        """Return descriptions for skills that can be selected by the router."""
        return {
            skill.router_action: skill.description
            for skill in _load_skills().values()
            if skill.router_action is not None
        }
