"""Formatting helpers for dynamically discovered Workspace MCP tools."""

import json
from typing import Any


def workspace_catalog(tools: list[dict[str, Any]]) -> str:
    """Format the complete discovered tool catalog as compact reference data.

    Do not truncate schemas here: required fields are often near the end of an
    upstream schema, and clipping them makes otherwise valid tool selection
    impossible. Compact JSON keeps the catalog smaller without losing fields.
    """
    entries = []
    for tool in sorted(tools, key=lambda item: str(item.get("name", ""))):
        schema = json.dumps(
            tool.get("input_schema") or {},
            ensure_ascii=False,
            separators=(",", ":"),
        )
        entries.append(
            f"- {tool['name']}: {tool.get('description', '')}\n"
            f"  input schema: {schema}"
        )
    return "\n".join(entries)
