"""Small deterministic routing guard for explicit local file requests."""

import re
from collections.abc import Iterable, Sequence

_LOCAL_FILE_ACTION_RE = re.compile(
    r"\b(?:search\w*|find\w*|look\w*|list\w*|read\w*|open\w*|inspect\w*|"
    r"check\w*|browse\w*|retry|re-?search\w*|cerc\w*|trov\w*|elenc\w*|"
    r"legg\w*|apr\w*|ispezion\w*|controll\w*|esplor\w*|riprov\w*|guard\w*)\b",
    re.IGNORECASE,
)
_LOCAL_FILE_TARGET_RE = re.compile(
    r"\b(?:files?|folders?|directories|directory|documents?|paths?|cartell\w*|"
    r"document\w*|percors\w*|file locali|filesystem|file system)\b",
    re.IGNORECASE,
)


def should_force_local_filesystem(
    query: str, allowed: Sequence[str], selected_actions: Iterable[str]
) -> bool:
    """Force filesystem routing for an explicit file/folder request when available."""
    return (
        "filesystem" in allowed
        and "filesystem" not in selected_actions
        and _LOCAL_FILE_ACTION_RE.search(query) is not None
        and _LOCAL_FILE_TARGET_RE.search(query) is not None
    )
