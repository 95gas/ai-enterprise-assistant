import asyncio
from pathlib import Path

import pytest

from src.shared.hitl.gate import HITLApprovalRequired, HITLGate
from src.tools.harness_filesystem import (
    FilesystemHarnessClient,
    normalize_allowed_paths,
)


def test_normalize_allowed_paths_is_syntactic_and_deduplicates(tmp_path):
    folder = tmp_path / "notes"
    file_path = folder / "todo.txt"

    assert normalize_allowed_paths([str(folder), str(folder), str(file_path)]) == [
        str(folder),
        str(file_path),
    ]


def test_normalize_allowed_paths_rejects_empty_and_root_grants(tmp_path):
    with pytest.raises(ValueError, match="absolute"):
        normalize_allowed_paths(["relative/path"])

    with pytest.raises(ValueError, match="Root paths"):
        normalize_allowed_paths([str(Path(tmp_path.anchor))])


def test_normalize_allowed_paths_accepts_remote_windows_paths():
    assert normalize_allowed_paths([r"C:\Users\person\Documents\notes"]) == [
        r"C:\Users\person\Documents\notes"
    ]


def test_file_grant_virtual_path_maps_to_exact_file():
    client = FilesystemHarnessClient(
        "user@example.test", [r"C:\Users\person\Documents\todo.txt"], object()
    )

    assert client._display_arguments({"path": "grant-0/todo.txt"}) == {
        "path": r"C:\Users\person\Documents\todo.txt"
    }


def test_read_only_tools_can_address_workspace_root(monkeypatch):
    client = FilesystemHarnessClient(
        "user@example.test", [r"C:\Users\person\Documents"], object()
    )
    calls = []

    async def fake_tool(tool_name, arguments):
        calls.append((tool_name, arguments))
        return "grant-0"

    monkeypatch.setattr(client, "_call_harness_tool", fake_tool)
    result = asyncio.run(
        client.call_tool(
            "list_directory", {"path": "."}, approval_id=None, chat_id="chat-1"
        )
    )

    assert result == "grant-0"
    assert calls == [("list_directory", {"path": "."})]


def test_mutating_tool_is_paused_until_explicit_approval():
    gate = HITLGate(auto_approve=False)
    client = FilesystemHarnessClient(
        "user@example.test", [r"C:\Users\person\Documents"], gate
    )
    calls = []

    async def fake_tool(tool_name, arguments):
        calls.append((tool_name, arguments))
        return "Written."

    client._call_harness_tool = fake_tool
    arguments = {"path": "grant-0/new.txt", "content": "hello"}

    async def attempt(approval_id=None):
        return await client.call_tool(
            "write_file", arguments, approval_id=approval_id, chat_id="chat-1"
        )

    with pytest.raises(HITLApprovalRequired) as approval:
        asyncio.run(attempt())
    assert calls == []

    gate.approve(approval.value.approval_id, decided_by="reviewer@example.test")
    assert asyncio.run(attempt(approval.value.approval_id)) == "Written."
    assert calls == [("write_file", arguments)]


def test_read_only_calls_do_not_request_human_approval():
    client = FilesystemHarnessClient(
        "user@example.test", [r"C:\Users\person\Documents"], object()
    )

    async def fake_tool(tool_name, arguments):
        return "Read result"

    client._call_harness_tool = fake_tool
    assert (
        asyncio.run(
            client.call_tool(
                "read_file",
                {"path": "grant-0/file.txt"},
                approval_id=None,
                chat_id="chat-1",
            )
        )
        == "Read result"
    )


def test_workspace_path_traversal_is_rejected_for_mutations():
    client = FilesystemHarnessClient(
        "user@example.test", [r"C:\Users\person\Documents"], HITLGate()
    )
    with pytest.raises(PermissionError, match="outside the allowed"):
        client._display_arguments({"path": "grant-0/../secret.txt"})


def test_local_agent_validation_refreshes_grants(monkeypatch):
    from src.tools import harness_filesystem

    calls = []

    async def fake_request(agent_id, operation, payload):
        calls.append((agent_id, operation, payload))
        return {"paths": [r"C:\Users\person\Documents"]}

    monkeypatch.setattr(
        harness_filesystem.local_filesystem_agent_registry,
        "request",
        fake_request,
    )
    client = FilesystemHarnessClient(
        "user@example.test",
        [r"C:\Users\person\Documents", r"C:\Users\person\Documents"],
        object(),
    )

    asyncio.run(client._validate_paths())

    assert client.allowed_paths == [r"C:\Users\person\Documents"]
    assert calls == [
        (
            "user@example.test",
            "validate",
            {"paths": [r"C:\Users\person\Documents"]},
        )
    ]
