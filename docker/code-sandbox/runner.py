import json
import os
import re
import resource
import shutil
import signal
import subprocess
import tempfile
import time
from pathlib import Path, PurePosixPath


ROOT = Path(os.getenv("CODE_SANDBOX_JOBS_DIR", "/sandbox_jobs"))
WORKDIR = Path(os.getenv("CODE_SANDBOX_WORKDIR", "/tmp/code-sandbox"))
# The third slot is for the assistant-generated entrypoint alongside two uploads.
MAX_FILES = 3
MAX_FILE_BYTES = 256_000
MAX_WORKSPACE_BYTES = 1_000_000
MAX_LOG_BYTES = 64_000
PROCESS_TIMEOUT_SECONDS = 20
SANDBOX_UID = 65534
SANDBOX_GID = 65534


def _validate_job(job):
    """Validate job."""
    language = job.get("language")
    if language not in {"python", "javascript", "typescript"}:
        raise ValueError("Unsupported language.")

    files = job.get("files")
    if not isinstance(files, dict) or not files or len(files) > MAX_FILES:
        raise ValueError("Invalid workspace file list.")

    normalized = {}
    total_bytes = 0
    for name, content in files.items():
        if not isinstance(name, str) or not isinstance(content, str):
            raise ValueError("Workspace files must contain text.")
        name = name.replace("\\", "/")
        path = PurePosixPath(name)
        if (
            not name
            or path.is_absolute()
            or any(part in {"", ".", ".."} for part in path.parts)
            or re.match(r"^[A-Za-z]:", name)
        ):
            raise ValueError("Invalid workspace path.")
        size = len(content.encode("utf-8"))
        if size > MAX_FILE_BYTES:
            raise ValueError("Workspace file exceeds the size limit.")
        total_bytes += size
        normalized[name] = content

    if total_bytes > MAX_WORKSPACE_BYTES:
        raise ValueError("Workspace exceeds the size limit.")
    if not isinstance(job.get("run_tests", False), bool):
        raise ValueError("run_tests must be a boolean.")
    return language, normalized, job.get("run_tests", False)


def _command_for(language, run_tests):
    """Build the execution command for the requested language."""
    if language == "python":
        return (
            ["python", "-B", "-m", "pytest", "-q"]
            if run_tests
            else ["python", "-B", "main.py"]
        )
    if language == "javascript":
        return ["node", "--test"] if run_tests else ["node", "main.js"]
    return ["tsx", "--test"] if run_tests else ["tsx", "main.ts"]


def _limit_process(language):
    """Apply resource limits to the execution process."""
    resource.setrlimit(resource.RLIMIT_CPU, (15, 15))
    if language == "python":
        resource.setrlimit(resource.RLIMIT_AS, (512 * 1024 * 1024, 512 * 1024 * 1024))
    resource.setrlimit(resource.RLIMIT_FSIZE, (1_000_000, 1_000_000))
    resource.setrlimit(resource.RLIMIT_NPROC, (32, 32))
    resource.setrlimit(resource.RLIMIT_NOFILE, (64, 64))
    os.setgid(SANDBOX_GID)
    os.setuid(SANDBOX_UID)


def _restore_workspace_permissions(workspace):
    """Restore normal permissions on the workspace."""
    for current, directories, files in os.walk(
        workspace,
        topdown=True,
        followlinks=False,
    ):
        for name in directories:
            path = Path(current) / name
            if path.is_symlink():
                os.chown(path, 0, 0, follow_symlinks=False)
                continue
            os.chown(path, 0, 0)
            path.chmod(0o700)
        for name in files:
            os.chown(Path(current) / name, 0, 0, follow_symlinks=False)
    workspace.chmod(0o700)


def _execute(language, files, run_tests):
    """Execute the requested value."""
    command = _command_for(language, run_tests)
    WORKDIR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="job-", dir=WORKDIR) as directory:
        workspace = Path(directory)
        for name, content in files.items():
            path = workspace / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        for path in sorted(workspace.rglob("*"), reverse=True):
            if path.is_dir():
                path.chmod(0o777)
            else:
                os.chown(path, SANDBOX_UID, SANDBOX_GID)
        workspace.chmod(0o777)

        log_path = workspace.parent / f"output-{workspace.name}.log"
        env = {
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "HOME": str(workspace),
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONNOUSERSITE": "1",
            "npm_config_cache": str(workspace / ".npm-cache"),
        }
        timed_out = False
        try:
            with log_path.open("wb") as output:
                process = subprocess.Popen(
                    command,
                    cwd=workspace,
                    stdin=subprocess.DEVNULL,
                    stdout=output,
                    stderr=subprocess.STDOUT,
                    env=env,
                    start_new_session=True,
                    preexec_fn=lambda: _limit_process(language),
                )
                try:
                    process.wait(timeout=PROCESS_TIMEOUT_SECONDS)
                except subprocess.TimeoutExpired:
                    timed_out = True
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait()
            output = log_path.read_bytes()[:MAX_LOG_BYTES].decode(
                "utf-8", errors="replace"
            )
            return {
                "exit_code": process.returncode,
                "timed_out": timed_out,
                "command": " ".join(command),
                "output": output,
            }
        finally:
            _restore_workspace_permissions(workspace)
            log_path.unlink(missing_ok=True)


def _write_result(job_id, result):
    """Write result."""
    results_dir = ROOT / "results"
    results_dir.mkdir(parents=True, exist_ok=True)
    temporary = results_dir / f".{job_id}.tmp"
    destination = results_dir / f"{job_id}.json"
    temporary.write_text(json.dumps(result), encoding="utf-8")
    os.replace(temporary, destination)


def _process_job(request_path):
    """Process job."""
    job_id = request_path.stem
    if not re.fullmatch(r"[a-f0-9-]{36}", job_id):
        request_path.unlink(missing_ok=True)
        return
    processing_path = ROOT / "processing" / request_path.name
    processing_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.replace(request_path, processing_path)
    except FileNotFoundError:
        return

    try:
        job = json.loads(processing_path.read_text(encoding="utf-8"))
        if job.get("job_id") != job_id:
            raise ValueError("Invalid job identifier.")
        language, files, run_tests = _validate_job(job)
        result = _execute(language, files, run_tests)
    except Exception as exc:
        result = {
            "exit_code": 1,
            "timed_out": False,
            "command": "validation",
            "output": f"Sandbox job failed: {exc}",
        }
    finally:
        processing_path.unlink(missing_ok=True)
    _write_result(job_id, result)


def main():
    """Run the application entry point."""
    ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    for directory in ("requests", "results", "processing"):
        path = ROOT / directory
        path.mkdir(mode=0o700, exist_ok=True)
        path.chmod(0o700)
    while True:
        for request_path in sorted((ROOT / "requests").glob("*.json")):
            _process_job(request_path)
        time.sleep(0.1)


if __name__ == "__main__":
    main()
