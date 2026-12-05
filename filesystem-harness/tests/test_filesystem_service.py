import asyncio
import base64

import pytest

import main


def test_harness_tool_reads_through_companion_workspace(monkeypatch):
    calls = []

    def fake_companion(route, payload):
        calls.append((route, payload))
        if route == "workspace/realpath":
            return {"path": payload["path"]}
        if route == "workspace/stat":
            return {
                "name": "notes.txt",
                "path": payload["path"],
                "is_dir": False,
                "size": 5,
            }
        if route == "workspace/read":
            return {"content_base64": base64.b64encode(b"hello").decode("ascii")}
        raise AssertionError(f"Unexpected companion operation: {route}")

    monkeypatch.setattr(main, "_http_json", fake_companion)

    result = asyncio.run(
        main.call_harness_tool(
            main.ToolCall(
                paths=[r"C:\Users\person\docs"],
                tool_name="read_file",
                arguments={"path": "grant-0/notes.txt"},
            )
        )
    )

    assert "hello" in result
    assert any(route == "workspace/read" for route, _ in calls)
    assert all(payload["path"].startswith("/workspace") for _, payload in calls)


def test_unapproved_mutation_is_rejected_before_workspace_access(monkeypatch):
    calls = []
    monkeypatch.setattr(main, "_http_json", lambda *args: calls.append(args))

    with pytest.raises(PermissionError, match="chat approval"):
        asyncio.run(
            main.call_harness_tool(
                main.ToolCall(
                    paths=[r"C:\Users\person\docs"],
                    tool_name="write_file",
                    arguments={"path": "grant-0/notes.txt", "content": "new"},
                )
            )
        )

    assert calls == []


def test_denied_grant_is_returned_as_a_correctable_tool_result(monkeypatch):
    monkeypatch.setenv("FILESYSTEM_COMPANION_TOKEN", "service-token")
    calls = []

    def fake_companion(route, payload):
        calls.append((route, payload))
        return {"path": payload["path"]}

    monkeypatch.setattr(main, "_http_json", fake_companion)
    result = asyncio.run(
        main.call_tool(
            main.ToolCall(
                paths=[r"C:\Users\person\docs"],
                tool_name="read_file",
                arguments={"path": "grant-1/secret.txt"},
            ),
            authorization="Bearer service-token",
        )
    )

    assert "does not match any allowed pattern" in result["result"]
    assert not any(route == "workspace/read" for route, _ in calls)


def test_invalid_arguments_are_returned_without_accessing_the_companion(monkeypatch):
    monkeypatch.setenv("FILESYSTEM_COMPANION_TOKEN", "service-token")
    calls = []
    monkeypatch.setattr(main, "_http_json", lambda *args: calls.append(args))

    result = asyncio.run(
        main.call_tool(
            main.ToolCall(
                paths=[r"C:\Users\person\docs"],
                tool_name="read_file",
                arguments={"path": 7},
            ),
            authorization="Bearer service-token",
        )
    )

    assert "Invalid filesystem arguments" in result["result"]
    assert calls == []


def test_unknown_or_non_filesystem_tools_are_rejected():
    with pytest.raises(PermissionError, match="not permitted"):
        asyncio.run(
            main.call_harness_tool(
                main.ToolCall(
                    paths=[r"C:\Users\person\docs"],
                    tool_name="shell",
                    arguments={"command": "dir"},
                )
            )
        )


def test_catalog_is_aligned_with_registered_harness_tools():
    assert [tool["name"] for tool in main.TOOL_CATALOG] == list(main.FILESYSTEM_TOOLS)
