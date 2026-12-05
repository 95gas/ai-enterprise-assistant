"""User-scoped Pydantic AI Harness filesystem access with approval-gated writes."""

from __future__ import annotations

import asyncio
import json
import ntpath
import os
import posixpath
from pathlib import Path
from typing import Any, ClassVar
from urllib.parse import urljoin

import requests

from src.features.rag.chat.shared.hitl.gate import HITLGate

WRITE_TOOLS = frozenset({"write_file", "edit_file", "create_directory"})
_PATH_KEYS = frozenset({"path", "paths", "source", "destination", "oldpath", "newpath"})


def normalize_allowed_paths(paths: Any) -> list[str]:
    """Validate user grants and return canonical absolute paths from their owner host."""
    if not isinstance(paths, list) or len(paths) > 128:
        raise ValueError("mcp_allowed_paths must be an array of at most 128 paths.")
    if not paths:
        return []
    companion_url = os.getenv("FILESYSTEM_COMPANION_URL", "").rstrip("/")
    if companion_url:
        token = os.getenv("FILESYSTEM_COMPANION_TOKEN", "")
        if not token:
            raise ValueError(
                "The local filesystem companion is configured without an API token."
            )
        try:
            with requests.Session() as session:
                session.trust_env = False
                response = session.post(
                    urljoin(f"{companion_url}/", "validate"),
                    json={"paths": paths},
                    headers={"Authorization": f"Bearer {token}"},
                    timeout=15,
                )
            payload = response.json()
        except (requests.RequestException, ValueError) as exc:
            raise ValueError(
                "Cannot reach the local filesystem agent. Start it on the Windows computer "
                "and check the companion URL/token in the backend settings."
            ) from exc
        if not response.ok:
            raise ValueError(
                payload.get("error", "The local path could not be validated.")
            )
        return payload["paths"]

    if os.name != "nt" and any(
        isinstance(path, str)
        and (
            (len(path) > 2 and path[1] == ":" and path[2] in "\\/")
            or path.startswith("\\\\")
        )
        for path in paths
    ):
        raise ValueError(
            "This is a Windows computer path, but the backend is running on Linux. "
            "Start the AskMe local filesystem agent and configure its URL and token "
            "in the backend before saving Windows paths."
        )

    normalized: list[str] = []
    seen: set[str] = set()
    for raw_path in paths:
        if not isinstance(raw_path, str) or not raw_path.strip():
            raise ValueError("Allowed paths must be non-empty strings.")
        try:
            path = Path(raw_path.strip()).expanduser().resolve(strict=True)
        except (OSError, RuntimeError) as exc:
            raise ValueError(f"Allowed path does not exist: {raw_path}") from exc
        if not path.is_dir() and not path.is_file():
            raise ValueError(f"Allowed path is not a file or directory: {raw_path}")
        if path == Path(path.anchor).resolve():
            raise ValueError(f"Root paths cannot be allowed: {raw_path}")
        canonical = str(path)
        key = os.path.normcase(canonical)
        if key not in seen:
            normalized.append(canonical)
            seen.add(key)
    return normalized


def _is_within(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False


class FilesystemHarnessClient:
    """Short-lived client for the isolated Harness service, scoped to saved grants."""

    _user_locks: ClassVar[dict[str, asyncio.Lock]] = {}

    def __init__(self, user_email: str, paths: list[str], hitl_gate: HITLGate) -> None:
        self.user_email = user_email
        self.service_url = os.getenv("FILESYSTEM_HARNESS_URL", "").rstrip("/")
        self.companion_url = os.getenv("FILESYSTEM_COMPANION_URL", "").rstrip("/")
        self.token = os.getenv("FILESYSTEM_COMPANION_TOKEN", "")
        # Host paths returned by the companion are opaque on a Linux backend.
        self.allowed_paths = (
            list(paths)
            if self.companion_url
            else [str(Path(path).resolve(strict=True)) for path in paths]
        )
        self.hitl_gate = hitl_gate

    def workspace_grants(self) -> list[dict[str, str]]:
        """Give the specialist the virtual workspace roots and their user-visible paths."""
        return [
            {
                "workspace_path": f"grant-{index}",
                "path": str(path),
            }
            for index, path in enumerate(self.allowed_paths)
        ]

    def _headers(self) -> dict[str, str]:
        if not self.token:
            raise RuntimeError("The filesystem companion API token is not configured.")
        return {"Authorization": f"Bearer {self.token}"}

    async def _validate_paths(self) -> None:
        """Revalidate grants on their owner computer without blocking the chat loop."""
        import httpx

        if not self.companion_url:
            return
        try:
            async with httpx.AsyncClient(timeout=15, trust_env=False) as client:
                response = await client.post(
                    f"{self.companion_url}/validate",
                    json={"paths": self.allowed_paths},
                    headers=self._headers(),
                )
                result = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise RuntimeError(
                "Cannot reach the local filesystem agent. Start it on the computer "
                "that owns these files."
            ) from exc
        if not response.is_success:
            raise ValueError(
                result.get("error", "The saved local paths could not be validated.")
            )
        self.allowed_paths = list(result.get("paths", []))

    async def _request(self, route: str, payload: dict[str, Any]) -> dict[str, Any]:
        import httpx

        if not self.service_url:
            raise RuntimeError(
                "The Pydantic AI Harness filesystem service is not configured. "
                "Set FILESYSTEM_HARNESS_URL and start the filesystem-harness service."
            )
        try:
            async with httpx.AsyncClient(timeout=90, trust_env=False) as client:
                response = await client.post(
                    f"{self.service_url}/{route.lstrip('/')}",
                    json=payload,
                    headers=self._headers(),
                )
                result = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise RuntimeError(
                "Cannot reach the Pydantic AI Harness filesystem service."
            ) from exc
        if not response.is_success:
            message = result.get(
                "detail", result.get("error", "Filesystem request rejected.")
            )
            if response.status_code in {400, 403}:
                raise PermissionError(str(message))
            raise RuntimeError(str(message))
        if not isinstance(result, dict):
            raise TypeError("The filesystem service returned an invalid response.")
        return result

    @staticmethod
    def _virtual_to_display_path(raw_path: Any, allowed_paths: list[str]) -> str:
        if not isinstance(raw_path, str) or not raw_path.strip():
            raise PermissionError("Filesystem tool requires a valid path.")
        normalized = raw_path.strip().replace("\\", "/")
        if normalized.startswith("/workspace/"):
            normalized = normalized[len("/workspace/") :]
        elif normalized == "/workspace":
            normalized = ""
        parts = normalized.split("/") if normalized else []
        if not parts:
            raise PermissionError("The workspace root is not a granted file path.")
        grant = parts[0]
        if not grant.startswith("grant-") or not grant[6:].isdigit():
            raise PermissionError("Path is outside the allowed local paths.")
        index = int(grant[6:])
        if index >= len(allowed_paths) or any(part in {".", ".."} for part in parts):
            raise PermissionError("Path is outside the allowed local paths.")
        tail = parts[1:]
        base = allowed_paths[index]
        is_windows_path = ntpath.splitdrive(base)[0] != "" or base.startswith("\\\\")
        if is_windows_path:
            if (
                len(tail) == 1
                and tail[0].casefold() == ntpath.basename(base).casefold()
            ):
                target = ntpath.normpath(base)
            else:
                target = ntpath.normpath(ntpath.join(base, *tail))
            try:
                contained = ntpath.commonpath(
                    (ntpath.normcase(base), ntpath.normcase(target))
                ) == ntpath.normcase(base)
            except ValueError:
                contained = False
        else:
            if len(tail) == 1 and tail[0] == posixpath.basename(base):
                target = posixpath.normpath(base)
            else:
                target = posixpath.normpath(posixpath.join(base, *tail))
            try:
                contained = posixpath.commonpath((base, target)) == base
            except ValueError:
                contained = False
        if not contained:
            raise PermissionError("Path is outside the allowed local paths.")
        return target

    def _display_arguments(self, arguments: dict[str, Any]) -> dict[str, Any]:
        display = dict(arguments)
        for key, value in arguments.items():
            if key.casefold() not in _PATH_KEYS:
                continue
            if isinstance(value, list):
                display[key] = [
                    self._virtual_to_display_path(item, self.allowed_paths)
                    for item in value
                ]
            else:
                display[key] = self._virtual_to_display_path(value, self.allowed_paths)
        return display

    async def list_tools(self) -> list[dict[str, Any]]:
        if not self.allowed_paths or not self.service_url or not self.companion_url:
            return []
        await self._validate_paths()
        result = await self._request("tools/list", {})
        return list(result.get("tools", []))

    async def call_tool(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        *,
        approval_id: str | None,
        chat_id: str,
    ) -> str:
        if tool_name in WRITE_TOOLS:
            display_arguments = self._display_arguments(arguments)
            await self.hitl_gate.require_approval(
                tool_name,
                display_arguments,
                user=self.user_email,
                chat_id=chat_id,
                approval_id=approval_id,
                explicit_user_approval=True,
            )
        lock = self._user_locks.setdefault(self.user_email, asyncio.Lock())
        async with lock:
            result = await self._request(
                "tools/call",
                {
                    "paths": self.allowed_paths,
                    "tool_name": tool_name,
                    "arguments": arguments,
                    "approved": tool_name in WRITE_TOOLS,
                },
            )
        return str(result.get("result", ""))


def filesystem_catalog(tools: list[dict[str, Any]]) -> str:
    """Format Harness filesystem tools for the tool-selection specialist."""
    return "\n".join(
        f"- {tool['name']}: {tool.get('description', '')[:350]}\n"
        f"  input schema: {json.dumps(tool.get('input_schema') or {}, ensure_ascii=False)[:2400]}"
        for tool in tools
    )
