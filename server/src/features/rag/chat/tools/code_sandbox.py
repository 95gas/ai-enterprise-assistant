from __future__ import annotations

import asyncio
import json
import os
import re
import uuid
from pathlib import Path, PurePosixPath
from typing import Literal

from src.features.rag.chat.shared.agent_runtime.events import ProgressReporter
from src.features.rag.chat.shared.hitl.gate import HITLGate, default_hitl_gate

SUPPORTED_LANGUAGES = {"python", "javascript", "typescript"}
MAX_FILES = 2
MAX_FILE_BYTES = 256_000
MAX_WORKSPACE_BYTES = 1_000_000
MAX_OUTPUT_BYTES = 64_000


def validate_workspace_files(files: dict[str, str] | None = None) -> dict[str, str]:
    """Validate workspace paths, text contents, and aggregate size limits."""
    if files is None:
        files = {}
    if not isinstance(files, dict):
        raise ValueError("Workspace files must be provided as a map.")  # noqa: TRY004

    workspace: dict[str, str] = {}
    for name, content in files.items():
        if not isinstance(name, str) or not isinstance(content, str):
            raise ValueError(  # noqa: TRY004
                "Workspace files must map text paths to text content."
            )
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
    files: dict[str, str] | None = None,
) -> dict[str, str]:
    """Validate code and workspace files, adding code as the language entrypoint."""
    if language not in SUPPORTED_LANGUAGES:
        raise ValueError(f"Unsupported language: {language}")
    if not isinstance(code, str):
        raise ValueError("Code must be text.")  # noqa: TRY004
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
    files: dict[str, str] | None = None,
    run_tests: bool = False,
    timeout_seconds: float = 45,
) -> str:
    """Submit code to the isolated runner and return its bounded result output."""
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


class CodeSandboxTool:
    def __init__(
        self,
        hitl_gate: HITLGate = default_hitl_gate,
        run_code_fn=run_code,
    ) -> None:
        """Configure approval handling and the isolated code runner."""
        self.hitl_gate = hitl_gate
        self._run_code = run_code_fn

    async def execute(
        self,
        language: str,
        code: str,
        workspace_files: dict[str, str],
        *,
        run_tests: bool,
        user: str | None,
        session_id: str | None,
        approval_id: str | None,
        reporter: ProgressReporter,
    ) -> str:
        """Require user approval, execute code, and report sandbox progress."""
        progress_id = reporter.start(
            "code_execution", "Code execution", "Requesting approval to run code"
        )
        try:
            workspace = validate_workspace(language, code, workspace_files)
            await self.hitl_gate.require_approval(
                "run_code",
                {
                    "language": language,
                    "code": code,
                    "files": workspace,
                    "run_tests": run_tests,
                },
                user=user,
                chat_id=session_id,
                approval_id=approval_id,
                explicit_user_approval=True,
            )
            reporter.complete(
                progress_id, "code_execution", "Code execution", "Approval granted"
            )
            progress_id = reporter.start(
                "code_execution",
                "Code execution",
                "Running code in the isolated sandbox",
            )
            result = await self._run_code(
                language=language,
                code="",
                files=workspace,
                run_tests=run_tests,
            )
            passed = result.startswith("Sandbox run passed")
            if passed:
                reporter.complete(
                    progress_id,
                    "code_execution",
                    "Code execution",
                    "Sandbox run passed",
                )
            else:
                reporter.error(
                    progress_id,
                    "code_execution",
                    "Code execution",
                    "Sandbox run did not pass",
                )
            return result
        except Exception:
            reporter.error(
                progress_id,
                "code_execution",
                "Code execution",
                "Code execution failed",
            )
            raise
