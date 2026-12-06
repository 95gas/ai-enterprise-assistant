from __future__ import annotations

import asyncio
import base64
import json
import ntpath
import os
import posixpath
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import websockets
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

WORKSPACE_ROOT = "/workspace"
HOST_ROOT = Path(os.getenv("FILESYSTEM_HOST_ROOT_IN_CONTAINER", "/workspace-data"))
MAX_CONTENT_BYTES = 16 * 1024 * 1024
WRITE_OPERATIONS = {"workspace/write", "workspace/mkdir", "workspace/remove"}
BRIDGE_CONNECTED = False


class WorkspaceRequest(BaseModel):
    paths: list[str] = Field(max_length=128)
    path: str | None = None
    content_base64: str | None = None
    approved: bool = False


class BrowseRequest(BaseModel):
    path: str | None = None


def _is_windows_path(path: str) -> bool:
    return bool(ntpath.splitdrive(path)[0] or path.startswith("\\\\"))


def _host_prefix() -> str:
    prefix = os.getenv("FILESYSTEM_HOST_PREFIX", "").strip()
    if not prefix:
        raise RuntimeError(
            "FILESYSTEM_HOST_PREFIX must identify the mounted host root."
        )
    if _is_windows_path(prefix):
        return ntpath.normpath(prefix)
    return posixpath.normpath(prefix)


def _physical_host_path(raw_path: str, *, allow_prefix: bool = False) -> Path:
    """Map a user-visible host path into the agent's single mounted directory."""
    if not isinstance(raw_path, str) or not raw_path.strip():
        raise PermissionError("Allowed paths must be non-empty strings.")
    raw_path = raw_path.strip()
    prefix = _host_prefix()
    if _is_windows_path(prefix):
        candidate = ntpath.normpath(raw_path)
        try:
            contained = ntpath.commonpath(
                (ntpath.normcase(prefix), ntpath.normcase(candidate))
            ) == ntpath.normcase(prefix)
        except ValueError:
            contained = False
        if not contained:
            raise PermissionError("The granted path is outside the mounted host root.")
        relative = ntpath.relpath(candidate, prefix)
        if relative == "." and not allow_prefix:
            raise PermissionError("The mounted host root cannot be granted directly.")
        parts = [] if relative == "." else relative.split(ntpath.sep)
    else:
        candidate = posixpath.normpath(raw_path)
        try:
            relative = posixpath.relpath(candidate, prefix)
        except ValueError as exc:
            raise PermissionError(
                "The granted path is outside the mounted host root."
            ) from exc
        if relative == ".." or relative.startswith(f"..{posixpath.sep}"):
            raise PermissionError("The granted path is outside the mounted host root.")
        if relative == "." and not allow_prefix:
            raise PermissionError("The mounted host root cannot be granted directly.")
        parts = [] if relative == "." else relative.split(posixpath.sep)

    physical_root = HOST_ROOT.resolve(strict=True)
    physical = physical_root.joinpath(*parts)
    resolved = physical.resolve(strict=False)
    try:
        resolved.relative_to(physical_root)
    except ValueError as exc:
        raise PermissionError(
            "The granted path resolves outside the mounted root."
        ) from exc
    return resolved


def _normalize_grants(paths: list[str]) -> list[str]:
    if not isinstance(paths, list) or not paths or len(paths) > 128:
        raise ValueError("At least one and at most 128 local path grants are required.")
    normalized: list[str] = []
    seen: set[str] = set()
    for path in paths:
        physical = _physical_host_path(path)
        if not physical.exists() or not (physical.is_file() or physical.is_dir()):
            raise FileNotFoundError(f"Allowed path does not exist: {path}")
        key = (
            ntpath.normcase(ntpath.normpath(path))
            if _is_windows_path(path)
            else posixpath.normpath(path)
        )
        if key not in seen:
            normalized.append(path)
            seen.add(key)
    return normalized


def _browse_directory(raw_path: str | None = None) -> dict:
    """List one directory beneath the mounted root for the local path picker."""
    prefix = _host_prefix()
    root = HOST_ROOT.resolve(strict=True)
    is_windows = _is_windows_path(prefix)

    if raw_path is None or not raw_path.strip():
        parts: list[str] = []
    elif is_windows:
        candidate = ntpath.normpath(raw_path.strip())
        try:
            contained = ntpath.commonpath(
                (ntpath.normcase(prefix), ntpath.normcase(candidate))
            ) == ntpath.normcase(prefix)
        except ValueError:
            contained = False
        if not contained:
            raise PermissionError("The selected path is outside the mounted root.")
        relative = ntpath.relpath(candidate, prefix)
        parts = [] if relative == "." else relative.split(ntpath.sep)
    else:
        candidate = posixpath.normpath(raw_path.strip())
        try:
            relative = posixpath.relpath(candidate, prefix)
        except ValueError as exc:
            raise PermissionError(
                "The selected path is outside the mounted root."
            ) from exc
        if relative == ".." or relative.startswith(f"..{posixpath.sep}"):
            raise PermissionError("The selected path is outside the mounted root.")
        parts = [] if relative == "." else relative.split(posixpath.sep)

    physical = root.joinpath(*parts).resolve(strict=True)
    if not _within(physical, root):
        raise PermissionError("The selected path resolves outside the mounted root.")
    if not physical.is_dir():
        raise NotADirectoryError("Select a folder to continue browsing.")

    relative_parts = physical.relative_to(root).parts
    if is_windows:
        current_path = ntpath.normpath(ntpath.join(prefix, *relative_parts))
        parent_path = (
            ntpath.normpath(ntpath.join(prefix, *relative_parts[:-1]))
            if relative_parts
            else None
        )
    else:
        current_path = posixpath.normpath(posixpath.join(prefix, *relative_parts))
        parent_path = (
            posixpath.normpath(posixpath.join(prefix, *relative_parts[:-1]))
            if relative_parts
            else None
        )

    entries = []
    for child in physical.iterdir():
        try:
            resolved = child.resolve(strict=True)
            if not _within(resolved, root) or not (
                resolved.is_dir() or resolved.is_file()
            ):
                continue
            relative_child = resolved.relative_to(root).parts
            host_path = (
                ntpath.normpath(ntpath.join(prefix, *relative_child))
                if is_windows
                else posixpath.normpath(posixpath.join(prefix, *relative_child))
            )
            entries.append(
                {
                    "name": child.name,
                    "path": host_path,
                    "is_dir": resolved.is_dir(),
                    "size": resolved.stat().st_size if resolved.is_file() else None,
                }
            )
        except (OSError, RuntimeError):
            continue

    entries.sort(key=lambda entry: (not entry["is_dir"], entry["name"].casefold()))
    return {"path": current_path, "parent": parent_path, "entries": entries}


def _within(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False


def _workspace_target(paths: list[str], raw_path: str) -> dict:
    if not isinstance(raw_path, str) or not raw_path.strip():
        raise ValueError("Filesystem operation requires a valid workspace path.")
    virtual = posixpath.normpath(raw_path.strip().replace("\\", "/"))
    if virtual != WORKSPACE_ROOT and not virtual.startswith(f"{WORKSPACE_ROOT}/"):
        raise PermissionError("Path is outside the filesystem workspace.")
    relative = virtual[len(WORKSPACE_ROOT) :].lstrip("/")
    parts = relative.split("/") if relative else []
    if any(part in {"", ".", ".."} for part in parts):
        raise ValueError("Filesystem path is not valid.")
    if not parts:
        return {"kind": "workspace", "virtual": WORKSPACE_ROOT}
    if not parts[0].startswith("grant-") or not parts[0][6:].isdigit():
        raise PermissionError("Path is outside the allowed local paths.")
    index = int(parts[0][6:])
    if index >= len(paths):
        raise PermissionError("Local path grant is no longer available.")
    grant = _physical_host_path(paths[index])
    if not grant.exists():
        raise FileNotFoundError(f"Allowed path does not exist: {paths[index]}")
    tail = parts[1:]
    if grant.is_file():
        if not tail:
            return {
                "kind": "file-grant-root",
                "virtual": virtual,
                "grant": grant,
                "index": index,
            }
        if len(tail) != 1 or tail[0].casefold() != grant.name.casefold():
            raise PermissionError("Path is outside the allowed file grant.")
        return {
            "kind": "file",
            "virtual": virtual,
            "grant": grant,
            "root": grant.parent,
            "index": index,
            "physical": grant,
        }
    physical = grant.joinpath(*tail).resolve(strict=False)
    if not _within(physical, grant):
        raise PermissionError("Path resolves outside the allowed folder grant.")
    return {
        "kind": "directory-grant",
        "virtual": virtual,
        "grant": grant,
        "root": grant,
        "index": index,
        "physical": physical,
    }


def _entry(name: str, virtual: str, physical: Path) -> dict:
    info = physical.stat()
    return {
        "name": name,
        "path": posixpath.normpath(virtual),
        "is_dir": physical.is_dir(),
        "size": info.st_size if physical.is_file() else None,
    }


def _workspace_stat(paths: list[str], raw_path: str) -> dict:
    target = _workspace_target(paths, raw_path)
    if target["kind"] in {"workspace", "file-grant-root"}:
        return {
            "name": "workspace",
            "path": target["virtual"],
            "is_dir": True,
            "size": None,
        }
    return _entry(
        posixpath.basename(target["virtual"]), target["virtual"], target["physical"]
    )


def _workspace_list(paths: list[str], raw_path: str) -> dict:
    target = _workspace_target(paths, raw_path)
    if target["kind"] == "workspace":
        return {
            "entries": [
                {
                    "name": f"grant-{index}",
                    "path": f"{WORKSPACE_ROOT}/grant-{index}",
                    "is_dir": True,
                    "size": None,
                }
                for index, _ in enumerate(paths)
            ]
        }
    if target["kind"] == "file-grant-root":
        name = target["grant"].name
        return {
            "entries": [_entry(name, f"{target['virtual']}/{name}", target["grant"])]
        }
    if not target["physical"].is_dir():
        raise NotADirectoryError("Not a directory.")
    entries = []
    for child in sorted(target["physical"].iterdir()):
        resolved = child.resolve(strict=False)
        if not _within(resolved, target["root"]):
            continue
        entries.append(
            _entry(child.name, posixpath.join(target["virtual"], child.name), child)
        )
    return {"entries": entries}


def _workspace_realpath(paths: list[str], raw_path: str) -> dict:
    target = _workspace_target(paths, raw_path)
    if target["kind"] in {"workspace", "file-grant-root", "file"}:
        return {"path": target["virtual"]}
    resolved = target["physical"].resolve(strict=False)
    if not _within(resolved, target["root"]):
        raise PermissionError("Path resolves outside the allowed folder grant.")
    relative = resolved.relative_to(target["root"]).as_posix()
    return {
        "path": posixpath.join(WORKSPACE_ROOT, f"grant-{target['index']}", relative)
    }


async def _dispatch(operation: str, payload: dict) -> dict:
    paths = _normalize_grants(payload.get("paths", []))
    path = payload.get("path")
    if operation == "validate":
        return {"paths": paths}
    if operation == "workspace/realpath":
        return _workspace_realpath(paths, path)
    if operation == "workspace/stat":
        return _workspace_stat(paths, path)
    if operation == "workspace/list":
        return _workspace_list(paths, path)
    if operation == "workspace/exists":
        try:
            _workspace_stat(paths, path)
            return {"exists": True}
        except (FileNotFoundError, NotADirectoryError):
            return {"exists": False}

    target = _workspace_target(paths, path)
    if operation == "workspace/read":
        if target["kind"] in {"workspace", "file-grant-root"}:
            raise IsADirectoryError("Path is a directory.")
        if not target["physical"].is_file():
            raise IsADirectoryError("Path is a directory.")
        if target["physical"].stat().st_size > MAX_CONTENT_BYTES:
            raise ValueError("File is too large for a filesystem tool response.")
        return {
            "content_base64": base64.b64encode(target["physical"].read_bytes()).decode(
                "ascii"
            )
        }
    if operation in WRITE_OPERATIONS and payload.get("approved") is not True:
        raise PermissionError("An explicit chat approval is required for this change.")
    if operation == "workspace/write":
        if target["kind"] in {"workspace", "file-grant-root"}:
            raise IsADirectoryError("Workspace directory cannot be overwritten.")
        content = base64.b64decode(payload.get("content_base64", ""), validate=True)
        if len(content) > MAX_CONTENT_BYTES:
            raise ValueError("File content is too large.")
        target["physical"].parent.mkdir(parents=True, exist_ok=True)
        target["physical"].write_bytes(content)
        return {"written": True}
    if operation == "workspace/mkdir":
        if target["kind"] != "directory-grant":
            raise PermissionError("Only a folder grant can create directories.")
        target["physical"].mkdir(parents=True, exist_ok=True)
        return {"created": True}
    if operation == "workspace/remove":
        raise PermissionError(
            "File removal is not exposed by the Harness filesystem tools."
        )
    raise PermissionError(f"Unknown filesystem operation: {operation}")


async def _run_bridge() -> None:
    global BRIDGE_CONNECTED
    backend_url = os.getenv("FILESYSTEM_AGENT_BACKEND_URL", "").strip()
    agent_id = os.getenv("FILESYSTEM_AGENT_ID", "").strip().casefold()
    token = os.getenv("FILESYSTEM_AGENT_TOKEN", "")
    if not backend_url or not agent_id or not token:
        raise RuntimeError(
            "FILESYSTEM_AGENT_BACKEND_URL, FILESYSTEM_AGENT_ID, and FILESYSTEM_AGENT_TOKEN are required."
        )
    parsed = urlsplit(backend_url)
    query = dict(parse_qsl(parsed.query))
    query["agent_id"] = agent_id
    uri = urlunsplit(
        (
            parsed.scheme,
            parsed.netloc,
            parsed.path.rstrip("/") + "/filesystem/agent",
            urlencode(query),
            parsed.fragment,
        )
    )
    delay = 1
    while True:
        try:
            async with websockets.connect(
                uri,
                additional_headers={"Authorization": f"Bearer {token}"},
                ping_interval=20,
                ping_timeout=20,
                max_size=32 * 1024 * 1024,
            ) as websocket:
                BRIDGE_CONNECTED = True
                delay = 1
                async for raw_message in websocket:
                    message = json.loads(raw_message)
                    response = {"request_id": message.get("request_id", "")}
                    try:
                        response["result"] = await _dispatch(
                            str(message.get("operation", "")),
                            message.get("payload") or {},
                        )
                    except Exception as exc:  # noqa: BLE001 - return workspace errors to the remote tool.
                        response["error"] = str(exc)[:1000]
                        response["error_type"] = type(exc).__name__
                    await websocket.send(json.dumps(response))
        except asyncio.CancelledError:
            BRIDGE_CONNECTED = False
            raise
        except Exception as exc:  # noqa: BLE001 - keep the local agent reconnecting.
            BRIDGE_CONNECTED = False
            print(f"Filesystem agent disconnected: {exc}", flush=True)
            await asyncio.sleep(delay)
            delay = min(delay * 2, 30)


@asynccontextmanager
async def lifespan(app: FastAPI):
    HOST_ROOT.resolve(strict=True)
    task = asyncio.create_task(_run_bridge())
    app.state.bridge_task = task
    yield
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass


app = FastAPI(title="AskMe local filesystem agent", lifespan=lifespan)
allowed_origins = [
    origin.strip()
    for origin in os.getenv("FILESYSTEM_ALLOWED_ORIGINS", "").split(",")
    if origin.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type"],
)


@app.get("/health")
async def health() -> dict[str, bool | str]:
    return {
        "available": True,
        "agent_id": os.getenv("FILESYSTEM_AGENT_ID", ""),
        "connected": BRIDGE_CONNECTED,
    }


@app.post("/browse")
async def browse(request: BrowseRequest) -> dict:
    """List folders and files under the mounted root for the settings picker."""
    try:
        return _browse_directory(request.path)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Folder not found.") from exc
    except NotADirectoryError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
