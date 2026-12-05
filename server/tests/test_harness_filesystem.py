import asyncio
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from src.features.rag.chat.shared.hitl.gate import HITLApprovalRequired, HITLGate
from src.features.rag.chat.tools.harness_filesystem import (
    FilesystemHarnessClient,
    normalize_allowed_paths,
)


def test_normalize_allowed_paths_returns_absolute_unique_paths(tmp_path):
    folder = tmp_path / "notes"
    folder.mkdir()
    file_path = folder / "todo.txt"
    file_path.write_text("todo", encoding="utf-8")

    paths = normalize_allowed_paths([str(folder), str(folder), str(file_path)])

    assert paths == [str(folder.resolve()), str(file_path.resolve())]


def test_normalize_allowed_paths_rejects_missing_and_root_paths(tmp_path):
    with pytest.raises(ValueError, match="does not exist"):
        normalize_allowed_paths([str(tmp_path / "missing")])

    with pytest.raises(ValueError, match="Root paths"):
        normalize_allowed_paths([str(Path(tmp_path.anchor))])


def test_normalize_allowed_paths_uses_companion_for_host_paths(monkeypatch):
    from src.features.rag.chat.tools import harness_filesystem

    monkeypatch.setenv("FILESYSTEM_COMPANION_URL", "http://host.docker.internal:8765")
    monkeypatch.setenv("FILESYSTEM_COMPANION_TOKEN", "test-token")
    monkeypatch.setattr(
        harness_filesystem.requests.Session,
        "post",
        lambda *args, **kwargs: SimpleNamespace(
            ok=True, json=lambda: {"paths": [r"C:\Users\person\docs"]}
        ),
    )

    assert normalize_allowed_paths([r"C:\Users\person\docs"]) == [
        r"C:\Users\person\docs"
    ]


def test_windows_host_path_without_companion_has_friendly_error(monkeypatch):
    from src.features.rag.chat.tools import harness_filesystem

    monkeypatch.setattr(harness_filesystem.os, "name", "posix")
    monkeypatch.delenv("FILESYSTEM_COMPANION_URL", raising=False)
    with pytest.raises(ValueError, match="Start the AskMe local filesystem agent"):
        normalize_allowed_paths([r"C:\Users\person\docs"])


def test_harness_client_revalidates_host_grants_asynchronously(monkeypatch):
    monkeypatch.setenv("FILESYSTEM_COMPANION_URL", "http://host.docker.internal:8765")
    monkeypatch.setenv("FILESYSTEM_HARNESS_URL", "http://filesystem-harness:8766")
    monkeypatch.setenv("FILESYSTEM_COMPANION_TOKEN", "test-token")
    calls = []

    class FakeResponse:
        is_success = True

        @staticmethod
        def json():
            return {"paths": [r"C:\Users\person\docs"]}

    class FakeAsyncClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def post(self, url, **kwargs):
            calls.append((url, kwargs))
            return FakeResponse()

    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: FakeAsyncClient())
    client = FilesystemHarnessClient(
        "user@example.test",
        [r"C:\Users\person\docs", r"C:\Users\person\docs"],
        object(),
    )

    asyncio.run(client._validate_paths())

    assert client.allowed_paths == [r"C:\Users\person\docs"]
    assert calls[0][0] == "http://host.docker.internal:8765/validate"
    assert calls[0][1]["headers"] == {"Authorization": "Bearer test-token"}


def test_workspace_path_is_mapped_to_host_path_for_approval(monkeypatch):
    monkeypatch.setenv("FILESYSTEM_COMPANION_URL", "http://host.docker.internal:8765")
    monkeypatch.setenv("FILESYSTEM_HARNESS_URL", "http://filesystem-harness:8766")
    monkeypatch.setenv("FILESYSTEM_COMPANION_TOKEN", "test-token")
    client = FilesystemHarnessClient(
        "user@example.test", [r"C:\Users\person\docs"], object()
    )

    assert client._display_arguments({"path": "grant-0/notes/todo.md"}) == {
        "path": r"C:\Users\person\docs\notes\todo.md"
    }


def test_file_grant_virtual_path_maps_to_exact_file(monkeypatch):
    monkeypatch.setenv("FILESYSTEM_COMPANION_URL", "http://host.docker.internal:8765")
    monkeypatch.setenv("FILESYSTEM_COMPANION_TOKEN", "test-token")
    client = FilesystemHarnessClient(
        "user@example.test", [r"C:\Users\person\docs\todo.txt"], object()
    )

    assert client._display_arguments({"path": "grant-0/todo.txt"}) == {
        "path": r"C:\Users\person\docs\todo.txt"
    }


def test_read_only_tools_can_address_the_workspace_root(monkeypatch):
    monkeypatch.setenv("FILESYSTEM_COMPANION_URL", "http://host.docker.internal:8765")
    monkeypatch.setenv("FILESYSTEM_HARNESS_URL", "http://filesystem-harness:8766")
    monkeypatch.setenv("FILESYSTEM_COMPANION_TOKEN", "test-token")
    client = FilesystemHarnessClient(
        "user@example.test", [r"C:\Users\person\docs"], object()
    )
    calls = []

    async def fake_request(route, payload):
        calls.append((route, payload))
        return {"result": "grant-0"}

    client._request = fake_request
    result = asyncio.run(
        client.call_tool(
            "list_directory", {"path": "."}, approval_id=None, chat_id="chat-1"
        )
    )

    assert result == "grant-0"
    assert calls[0][1]["arguments"] == {"path": "."}


def test_mutating_tool_is_paused_until_explicit_approval(monkeypatch):
    monkeypatch.setenv("FILESYSTEM_COMPANION_URL", "http://host.docker.internal:8765")
    monkeypatch.setenv("FILESYSTEM_HARNESS_URL", "http://filesystem-harness:8766")
    monkeypatch.setenv("FILESYSTEM_COMPANION_TOKEN", "test-token")
    gate = HITLGate(auto_approve=False)
    client = FilesystemHarnessClient(
        "user@example.test", [r"C:\Users\person\docs"], gate
    )
    calls = []

    async def fake_request(route, payload):
        calls.append((route, payload))
        return {"result": "Written."}

    client._request = fake_request
    arguments = {"path": "grant-0/new.txt", "content": "hello"}

    async def attempt(approval_id=None):
        return await client.call_tool(
            "write_file", arguments, approval_id=approval_id, chat_id="chat-1"
        )

    with pytest.raises(HITLApprovalRequired) as approval:
        asyncio.run(attempt())
    assert calls == []

    gate.approve(approval.value.approval_id, decided_by="user@example.test")
    result = asyncio.run(attempt(approval.value.approval_id))

    assert result == "Written."
    assert len(calls) == 1
    assert calls[0][1]["approved"] is True
    assert calls[0][1]["arguments"] == arguments


def test_unapproved_write_is_not_sent_to_service(monkeypatch):
    monkeypatch.setenv("FILESYSTEM_COMPANION_URL", "http://host.docker.internal:8765")
    monkeypatch.setenv("FILESYSTEM_COMPANION_TOKEN", "test-token")
    gate = HITLGate(auto_approve=False)
    client = FilesystemHarnessClient(
        "user@example.test", [r"C:\Users\person\docs"], gate
    )
    with pytest.raises(HITLApprovalRequired):
        asyncio.run(
            client.call_tool(
                "write_file",
                {"path": "grant-0/new.txt", "content": "hello"},
                approval_id=None,
                chat_id="chat-1",
            )
        )
