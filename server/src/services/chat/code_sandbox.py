from __future__ import annotations

import asyncio
import json
import os
import re
import uuid
from pathlib import Path, PurePosixPath
from typing import Dict, Literal, Optional


SUPPORTED_LANGUAGES = {"python", "javascript", "typescript"}
MAX_FILES = 2
MAX_FILE_BYTES = 256_000
MAX_WORKSPACE_BYTES = 1_000_000
MAX_OUTPUT_BYTES = 64_000


def validate_workspace_files(files: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """Validate workspace files."""
    if files is None:
        files = {}
    if not isinstance(files, dict):
        raise ValueError("Workspace files must be provided as a map.")

    workspace: Dict[str, str] = {}
    for name, content in files.items():
        if not isinstance(name, str) or not isinstance(content, str):
            raise ValueError("Workspace files must map text paths to text content.")
        normalized = name.replace("\\", "/")
        path = PurePosixPath(normalized)
        if (
            not normalized
            or normalized in {".", ".."}
            or path.is_absolute()
            or any(part in {"", ".", ".."} for part in path.parts)
            or re.match(r"^[A-Za-z]:", normalized)
        ):
            raise ValueError(f"Invalid workspace path: {name}")
        if len(content.encode("utf-8")) > MAX_FILE_BYTES:
            raise ValueError(f"Workspace file is too large: {name}")
        workspace[normalized] = content

    if len(workspace) > MAX_FILES:
        raise ValueError(f"A workspace can contain at most {MAX_FILES} files.")
    if (
        sum(len(content.encode("utf-8")) for content in workspace.values())
        > MAX_WORKSPACE_BYTES
    ):
        raise ValueError("The workspace exceeds the 1 MB size limit.")

    return workspace


def validate_workspace(
    language: str,
    code: str,
    files: Optional[Dict[str, str]] = None,
) -> Dict[str, str]:
    """Validate workspace."""
    if language not in SUPPORTED_LANGUAGES:
        raise ValueError(f"Unsupported language: {language}")
    if not isinstance(code, str):
        raise ValueError("Code must be text.")
    if len(code.encode("utf-8")) > MAX_FILE_BYTES:
        raise ValueError("Code exceeds the 256 KB file size limit.")

    workspace = validate_workspace_files(files)
    entrypoint = {
        "python": "main.py",
        "javascript": "main.js",
        "typescript": "main.ts",
    }[language]
    if code:
        workspace[entrypoint] = code
    if not workspace:
        raise ValueError("Provide code or at least one workspace file.")
    return workspace


async def run_code(
    *,
    language: Literal["python", "javascript", "typescript"],
    code: str = "",
    files: Optional[Dict[str, str]] = None,
    run_tests: bool = False,
    timeout_seconds: float = 45,
) -> str:
    """Run code."""
    workspace = validate_workspace(language, code, files)
    jobs_dir = Path(os.getenv("CODE_SANDBOX_JOBS_DIR", "/sandbox_jobs"))
    requests_dir = jobs_dir / "requests"
    results_dir = jobs_dir / "results"
    requests_dir.mkdir(parents=True, exist_ok=True)
    results_dir.mkdir(parents=True, exist_ok=True)

    job_id = str(uuid.uuid4())
    request_path = requests_dir / f"{job_id}.json"
    result_path = results_dir / f"{job_id}.json"
    request = {
        "job_id": job_id,
        "language": language,
        "files": workspace,
        "run_tests": run_tests,
    }

    try:
        with request_path.open("x", encoding="utf-8") as request_file:
            json.dump(request, request_file, ensure_ascii=False)

        deadline = asyncio.get_running_loop().time() + timeout_seconds
        while asyncio.get_running_loop().time() < deadline:
            if result_path.exists():
                result = json.loads(
                    await asyncio.to_thread(result_path.read_text, encoding="utf-8")
                )
                output = str(result.get("output", ""))[:MAX_OUTPUT_BYTES]
                status = (
                    "timed out"
                    if result.get("timed_out")
                    else ("passed" if result.get("exit_code") == 0 else "failed")
                )
                return (
                    f"Sandbox run {status} (exit code: {result.get('exit_code')}).\n"
                    f"Command: {result.get('command', 'unknown')}\n"
                    f"Output:\n{output or '(no output)'}"
                )
            await asyncio.sleep(0.1)
        raise TimeoutError("The isolated code runner did not respond in time.")
    finally:
        request_path.unlink(missing_ok=True)
        result_path.unlink(missing_ok=True)
