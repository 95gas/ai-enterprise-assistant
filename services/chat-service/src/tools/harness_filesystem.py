"""User-scoped Pydantic AI Harness filesystem access with approval-gated writes."""

from __future__ import annotations

import asyncio
import json
import ntpath
import posixpath
from typing import Any, ClassVar

from src.shared.hitl.gate import HITLGate

from .local_agent_bridge import local_filesystem_agent_registry

WRITE_TOOLS = frozenset({"write_file", "edit_file", "create_directory"})
_PATH_KEYS = frozenset({"path", "paths", "source", "destination", "oldpath", "newpath"})


def normalize_allowed_paths(paths: Any) -> list[str]:
    """Normalize host path grants; the local agent validates them on the user's PC."""
    if not isinstance(paths, list) or len(paths) > 128:
        raise ValueError("mcp_allowed_paths must be an array of at most 128 paths.")
    normalized: list[str] = []
    seen: set[str] = set()
    for raw_path in paths:
        if not isinstance(raw_path, str) or not raw_path.strip():
            raise ValueError("Allowed paths must be non-empty strings.")
        value = raw_path.strip()
        if ntpath.splitdrive(value)[0] or value.startswith("\\\\"):
            if not ntpath.isabs(value):
                raise ValueError("Allowed Windows paths must be absolute.")
            canonical = ntpath.normpath(value)
            _, tail = ntpath.splitdrive(canonical)
            if not tail.strip("\\/"):
                raise ValueError(f"Root paths cannot be allowed: {raw_path}")
            key = ntpath.normcase(canonical)
        else:
            if not posixpath.isabs(value):
                raise ValueError("Allowed paths must be absolute.")
            canonical = posixpath.normpath(value)
            if canonical == "/":
                raise ValueError(f"Root paths cannot be allowed: {raw_path}")
            key = canonical
        if key not in seen:
            normalized.append(canonical)
            seen.add(key)
    return normalized


class FilesystemHarnessClient:
    """User-scoped Pydantic AI Harness tools bridged to a local Docker agent."""

    _user_locks: ClassVar[dict[str, asyncio.Lock]] = {}

    def __init__(self, user_email: str, paths: list[str], hitl_gate: HITLGate) -> None:
        self.user_email = user_email
        self.allowed_paths = normalize_allowed_paths(paths)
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

    async def _validate_paths(self) -> None:
        """Revalidate grants through the connected local Docker agent."""
        result = await local_filesystem_agent_registry.request(
            self.user_email, "validate", {"paths": self.allowed_paths}
        )
        self.allowed_paths = list(result.get("paths", []))

    async def _workspace_request(
        self, route: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        return await local_filesystem_agent_registry.request(
            self.user_email, f"workspace/{route.lstrip('/')}", payload
        )

    def _workspace_backend(self, paths: list[str], *, approved: bool) -> Any:
        """Build a workspace backend using the authenticated local-agent channel."""
        from pydantic_ai.workspaces import FileEntry

        client = self

        class CompanionWorkspaceBackend:
            def __init__(self) -> None:
                self.paths = paths

            @property
            def ref(self) -> None:
                return None

            async def working_dir(self) -> str:
                return "/workspace"

            def payload(self, path: str, *, mutation: bool = False) -> dict[str, Any]:
                request = {"paths": self.paths, "path": path}
                if mutation:
                    request["approved"] = approved
                return request

            async def read_bytes(self, path: str) -> bytes:
                import base64

                response = await client._workspace_request("read", self.payload(path))
                return base64.b64decode(response["content_base64"], validate=True)

            async def write_bytes(self, path: str, data: bytes) -> None:
                import base64

                await client._workspace_request(
                    "write",
                    {
                        **self.payload(path, mutation=True),
                        "content_base64": base64.b64encode(data).decode("ascii"),
                    },
                )

            async def stat(self, path: str) -> Any:
                response = await client._workspace_request("stat", self.payload(path))
                return FileEntry(**response)

            async def list_dir(self, path: str) -> list[Any]:
                response = await client._workspace_request("list", self.payload(path))
                return [FileEntry(**entry) for entry in response.get("entries", [])]

            async def make_dir(self, path: str) -> None:
                await client._workspace_request(
                    "mkdir", self.payload(path, mutation=True)
                )

            async def remove(self, path: str) -> None:
                await client._workspace_request(
                    "remove", self.payload(path, mutation=True)
                )

            async def exists(self, path: str) -> bool:
                response = await client._workspace_request("exists", self.payload(path))
                return bool(response.get("exists"))

            async def realpath(self, path: str) -> str:
                response = await client._workspace_request(
                    "realpath", self.payload(path)
                )
                return str(response["path"])

        return CompanionWorkspaceBackend()

    @staticmethod
    def _virtual_patterns(paths: list[str]) -> list[str]:
        patterns: list[str] = []
        for index, _ in enumerate(paths):
            grant = f"grant-{index}"
            patterns.extend((grant, f"{grant}/**"))
        return patterns

    @staticmethod
    def _filesystem_catalog() -> list[dict[str, Any]]:
        """Tool schemas exposed by the pinned Harness FileSystem toolset."""
        return [
            {
                "name": "read_file",
                "description": "Read a text file with line numbers, or view supported media.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string"},
                        "offset": {"type": "integer", "minimum": 1},
                        "limit": {"type": ["integer", "null"], "minimum": 1},
                    },
                    "required": ["path"],
                },
            },
            {
                "name": "write_file",
                "description": "Create or overwrite a text file. Requires explicit user approval.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string"},
                        "content": {"type": "string"},
                        "expected_hash": {"type": ["string", "null"]},
                    },
                    "required": ["path", "content"],
                },
            },
            {
                "name": "edit_file",
                "description": "Replace exact text in a file. Requires explicit user approval.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string"},
                        "old_text": {"type": "string"},
                        "new_text": {"type": "string"},
                        "expected_hash": {"type": ["string", "null"]},
                    },
                    "required": ["path", "old_text", "new_text"],
                },
            },
            {
                "name": "list_directory",
                "description": "List a directory's entries with types and sizes.",
                "input_schema": {
                    "type": "object",
                    "properties": {"path": {"type": "string"}},
                },
            },
            {
                "name": "search_files",
                "description": "Search file contents with a regular expression.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "pattern": {"type": "string"},
                        "path": {"type": "string"},
                        "include_glob": {"type": ["string", "null"]},
                    },
                    "required": ["pattern"],
                },
            },
            {
                "name": "find_files",
                "description": "Find files by a glob pattern.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "pattern": {"type": "string"},
                        "path": {"type": "string"},
                    },
                    "required": ["pattern"],
                },
            },
            {
                "name": "create_directory",
                "description": "Create a directory and any missing parents. Requires explicit user approval.",
                "input_schema": {
                    "type": "object",
                    "properties": {"path": {"type": "string"}},
                    "required": ["path"],
                },
            },
            {
                "name": "file_info",
                "description": "Inspect file or directory metadata.",
                "input_schema": {
                    "type": "object",
                    "properties": {"path": {"type": "string"}},
                    "required": ["path"],
                },
            },
        ]

    @staticmethod
    def _text_result(result: Any) -> str:
        if isinstance(result, str):
            return result
        if isinstance(result, list):
            text = []
            for item in result:
                if isinstance(item, str):
                    text.append(item)
                else:
                    media_type = getattr(item, "media_type", "binary content")
                    text.append(
                        f"[The file contains {media_type}; its content was not attached.]"
                    )
            return "\n".join(text)
        return str(result)

    async def _call_harness_tool(
        self, tool_name: str, arguments: dict[str, Any]
    ) -> str:
        try:
            from pydantic import TypeAdapter, ValidationError
            from pydantic_ai import ModelRetry
            from pydantic_ai_harness.file_system import (
                DEFAULT_TOOL_NAMES,
                CreateDirectoryArgs,
                EditFileArgs,
                FileInfoArgs,
                FileSystem,
                FindFilesArgs,
                ListDirectoryArgs,
                ReadFileArgs,
                SearchFilesArgs,
                WriteFileArgs,
            )
        except ImportError as exc:
            raise RuntimeError(
                "Pydantic AI Harness is not installed in this chat-service image."
            ) from exc

        argument_types = {
            "read_file": ReadFileArgs,
            "write_file": WriteFileArgs,
            "edit_file": EditFileArgs,
            "list_directory": ListDirectoryArgs,
            "search_files": SearchFilesArgs,
            "find_files": FindFilesArgs,
            "create_directory": CreateDirectoryArgs,
            "file_info": FileInfoArgs,
        }
        if tool_name not in argument_types:
            raise PermissionError(f"Filesystem tool is not permitted: {tool_name}")
        try:
            validated = TypeAdapter(argument_types[tool_name]).validate_python(
                arguments
            )
        except ValidationError as exc:
            return f"Invalid filesystem arguments: {exc}"
        if tool_name == "edit_file" and (
            not isinstance(validated.get("old_text"), str)
            or not isinstance(validated.get("new_text"), str)
            or validated.get("replacements") is not None
        ):
            raise ModelRetry(
                "edit_file requires one old_text/new_text replacement pair."
            )

        paths = self.allowed_paths
        filesystem = FileSystem(
            root_dir="/workspace",
            allowed_patterns=self._virtual_patterns(paths),
            tools=DEFAULT_TOOL_NAMES,
            max_read_lines=2000,
            max_read_chars=50_000,
            max_list_results=1000,
            max_search_results=1000,
            max_find_results=1000,
        )
        toolset = filesystem.get_toolset()
        try:
            output = await getattr(toolset, tool_name)(
                **dict(validated),
                workspace=self._workspace_backend(
                    paths, approved=tool_name in WRITE_TOOLS
                ),
            )
        except ModelRetry as exc:
            return f"Filesystem operation refused: {exc}"
        return self._text_result(output)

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
        if (
            not self.allowed_paths
            or not await local_filesystem_agent_registry.is_connected(self.user_email)
        ):
            return []
        await self._validate_paths()
        try:
            from pydantic_ai_harness.file_system import FileSystem  # noqa: F401
        except ImportError:
            return []
        return self._filesystem_catalog()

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
            return await self._call_harness_tool(tool_name, arguments)


def filesystem_catalog(tools: list[dict[str, Any]]) -> str:
    """Format Harness filesystem tools for the tool-selection specialist."""
    return "\n".join(
        f"- {tool['name']}: {tool.get('description', '')[:350]}\n"
        f"  input schema: {json.dumps(tool.get('input_schema') or {}, ensure_ascii=False)[:2400]}"
        for tool in tools
    )
