from __future__ import annotations

import asyncio
import base64
import json
import os
import urllib.error
import urllib.request
from collections.abc import Sequence
from typing import Any

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, Field, TypeAdapter, ValidationError
from pydantic_ai import ModelRetry
from pydantic_ai.workspaces import (
    FileEntry,
    SupportsFilesystem,
    SupportsRealpath,
    WorkspaceBackend,
)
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

WORKSPACE_ROOT = "/workspace"
FILESYSTEM_TOOLS = (
    "read_file",
    "write_file",
    "edit_file",
    "list_directory",
    "search_files",
    "find_files",
    "create_directory",
    "file_info",
)
WRITE_TOOLS = frozenset({"write_file", "edit_file", "create_directory"})
ARGUMENT_TYPES = {
    "read_file": ReadFileArgs,
    "write_file": WriteFileArgs,
    "edit_file": EditFileArgs,
    "list_directory": ListDirectoryArgs,
    "search_files": SearchFilesArgs,
    "find_files": FindFilesArgs,
    "create_directory": CreateDirectoryArgs,
    "file_info": FileInfoArgs,
}

TOOL_CATALOG: list[dict[str, Any]] = [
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


class ToolCall(BaseModel):
    paths: list[str] = Field(max_length=128)
    tool_name: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    approved: bool = False


def _http_json(path: str, payload: dict[str, Any]) -> dict[str, Any]:
    base_url = os.getenv("FILESYSTEM_COMPANION_URL", "").rstrip("/")
    token = os.getenv("FILESYSTEM_COMPANION_TOKEN", "")
    if not base_url or not token:
        raise RuntimeError("The local filesystem companion is not configured.")
    request = urllib.request.Request(
        f"{base_url}/{path.lstrip('/')}",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            result = json.loads(response.read())
    except urllib.error.HTTPError as exc:
        try:
            detail = json.loads(exc.read()).get("error", "Filesystem request rejected.")
        except (ValueError, AttributeError):
            detail = "Filesystem request rejected."
        if exc.code == 404:
            raise FileNotFoundError(detail) from exc
        if exc.code in {400, 403}:
            raise PermissionError(detail) from exc
        raise RuntimeError(detail) from exc
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        raise RuntimeError("Cannot reach the local filesystem companion.") from exc
    if not isinstance(result, dict):
        raise TypeError("The local filesystem companion returned an invalid response.")
    return result


class CompanionWorkspaceBackend(WorkspaceBackend, SupportsFilesystem, SupportsRealpath):
    """Filesystem-only Pydantic workspace backed by the Windows companion API."""

    def __init__(self, paths: list[str]):
        self.paths = paths

    @property
    def ref(self):
        return None

    async def working_dir(self) -> str:
        return WORKSPACE_ROOT

    async def read_bytes(self, path: str) -> bytes:
        result = await asyncio.to_thread(
            _http_json, "workspace/read", {"paths": self.paths, "path": path}
        )
        return base64.b64decode(result["content_base64"], validate=True)

    async def write_bytes(self, path: str, data: bytes) -> None:
        await asyncio.to_thread(
            _http_json,
            "workspace/write",
            {
                "paths": self.paths,
                "path": path,
                "content_base64": base64.b64encode(data).decode("ascii"),
            },
        )

    async def stat(self, path: str) -> FileEntry:
        result = await asyncio.to_thread(
            _http_json, "workspace/stat", {"paths": self.paths, "path": path}
        )
        return FileEntry(**result)

    async def list_dir(self, path: str) -> Sequence[FileEntry]:
        result = await asyncio.to_thread(
            _http_json, "workspace/list", {"paths": self.paths, "path": path}
        )
        return [FileEntry(**entry) for entry in result.get("entries", [])]

    async def make_dir(self, path: str) -> None:
        await asyncio.to_thread(
            _http_json, "workspace/mkdir", {"paths": self.paths, "path": path}
        )

    async def remove(self, path: str) -> None:
        await asyncio.to_thread(
            _http_json, "workspace/remove", {"paths": self.paths, "path": path}
        )

    async def exists(self, path: str) -> bool:
        result = await asyncio.to_thread(
            _http_json, "workspace/exists", {"paths": self.paths, "path": path}
        )
        return bool(result.get("exists"))

    async def realpath(self, path: str) -> str:
        result = await asyncio.to_thread(
            _http_json, "workspace/realpath", {"paths": self.paths, "path": path}
        )
        return str(result["path"])


def _virtual_patterns(paths: list[str]) -> list[str]:
    patterns: list[str] = []
    for index, _ in enumerate(paths):
        grant = f"grant-{index}"
        patterns.extend((grant, f"{grant}/**"))
    return patterns


def _text_result(result: Any) -> str:
    if isinstance(result, str):
        return result
    if isinstance(result, list):
        text: list[str] = []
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


def _validate_virtual_paths(paths: list[str]) -> None:
    if not paths or len(paths) > 128:
        raise PermissionError("No allowed local paths are configured.")
    for index, path in enumerate(paths):
        if not isinstance(path, str) or not path.strip():
            raise PermissionError("Allowed paths must be non-empty strings.")


async def call_harness_tool(call: ToolCall) -> str:
    if call.tool_name not in FILESYSTEM_TOOLS:
        raise PermissionError(f"Filesystem tool is not permitted: {call.tool_name}")
    if call.tool_name in WRITE_TOOLS and not call.approved:
        raise PermissionError("A chat approval is required before changing files.")
    _validate_virtual_paths(call.paths)

    filesystem = FileSystem(
        root_dir=WORKSPACE_ROOT,
        allowed_patterns=_virtual_patterns(call.paths),
        tools=DEFAULT_TOOL_NAMES,
        max_read_lines=2000,
        max_read_chars=50_000,
        max_list_results=1000,
        max_search_results=1000,
        max_find_results=1000,
    )
    toolset = filesystem.get_toolset()
    method = getattr(toolset, call.tool_name)
    arguments = TypeAdapter(ARGUMENT_TYPES[call.tool_name]).validate_python(
        call.arguments
    )
    if call.tool_name == "edit_file" and (
        not isinstance(arguments.get("old_text"), str)
        or not isinstance(arguments.get("new_text"), str)
        or arguments.get("replacements") is not None
    ):
        raise ModelRetry("edit_file requires one old_text/new_text replacement pair.")
    arguments = dict(arguments)
    output = await method(**arguments, workspace=CompanionWorkspaceBackend(call.paths))
    return _text_result(output)


app = FastAPI(title="AskMe Harness filesystem service")


def _authorize(authorization: str | None) -> None:
    token = os.getenv("FILESYSTEM_COMPANION_TOKEN", "")
    if not token or authorization != f"Bearer {token}":
        raise HTTPException(
            status_code=401, detail="Filesystem service authentication failed."
        )


@app.get("/health")
async def health() -> dict[str, bool]:
    return {"available": True}


@app.post("/tools/list")
async def list_tools(
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    _authorize(authorization)
    return {"tools": TOOL_CATALOG}


@app.post("/tools/call")
async def call_tool(
    call: ToolCall,
    authorization: str | None = Header(default=None),
) -> dict[str, str]:
    _authorize(authorization)
    try:
        return {"result": await call_harness_tool(call)}
    except ModelRetry as exc:
        return {"result": f"Filesystem operation refused: {exc}"}
    except ValidationError as exc:
        return {"result": f"Invalid filesystem arguments: {exc}"}
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except (ValueError, TypeError, OSError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
