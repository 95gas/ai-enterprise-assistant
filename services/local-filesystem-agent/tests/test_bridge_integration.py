import asyncio
import base64
import json
import sys
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

import pytest
import websockets
from fastapi import WebSocketDisconnect

import app as main

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPOSITORY_ROOT / "services" / "chat-service"))
from src.tools.local_agent_bridge import LocalFilesystemAgentRegistry


class WebSocketAdapter:
    """Adapt a real websockets connection to the chat registry's FastAPI interface."""

    def __init__(self, websocket):
        self.websocket = websocket
        request = websocket.request
        self.query_params = dict(parse_qsl(urlsplit(request.path).query))
        self.headers = request.headers

    async def accept(self):
        return None

    async def close(self, code: int, reason: str):
        await self.websocket.close(code=code, reason=reason)

    async def receive_json(self):
        try:
            return json.loads(await self.websocket.recv())
        except websockets.ConnectionClosed as exc:
            raise WebSocketDisconnect() from exc

    async def send_json(self, message):
        await self.websocket.send(json.dumps(message))


@pytest.mark.asyncio
async def test_chat_registry_to_local_agent_filesystem_flow(tmp_path, monkeypatch):
    host_root = tmp_path / "mounted"
    project = host_root / "Projects"
    project.mkdir(parents=True)
    (project / "notes.txt").write_text("before", encoding="utf-8")
    monkeypatch.setattr(main, "HOST_ROOT", host_root)
    monkeypatch.setenv("FILESYSTEM_HOST_PREFIX", r"C:\Users\person\Documents")
    monkeypatch.setenv("FILESYSTEM_AGENT_ID", "alice@example.com")
    monkeypatch.setenv("FILESYSTEM_AGENT_TOKEN", "alice-secret")
    monkeypatch.setenv(
        "FILESYSTEM_AGENT_TOKENS", '{"alice@example.com":"alice-secret"}'
    )

    registry = LocalFilesystemAgentRegistry()

    async def handle_connection(websocket):
        try:
            await registry.serve(WebSocketAdapter(websocket))
        except websockets.ConnectionClosed:
            pass

    async with websockets.serve(handle_connection, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        monkeypatch.setenv("FILESYSTEM_AGENT_BACKEND_URL", f"ws://127.0.0.1:{port}")
        bridge_task = asyncio.create_task(main._run_bridge())
        try:
            for _ in range(100):
                if await registry.is_connected("alice@example.com"):
                    break
                await asyncio.sleep(0.01)
            assert await registry.is_connected("alice@example.com")

            grants = [r"C:\Users\person\Documents\Projects"]
            read_result = await registry.request(
                "alice@example.com",
                "workspace/read",
                {"paths": grants, "path": "/workspace/grant-0/notes.txt"},
            )
            assert base64.b64decode(read_result["content_base64"]) == b"before"

            write_payload = {
                "paths": grants,
                "path": "/workspace/grant-0/notes.txt",
                "content_base64": "YWZ0ZXI=",
                "approved": False,
            }
            with pytest.raises(PermissionError, match="explicit chat approval"):
                await registry.request(
                    "alice@example.com", "workspace/write", write_payload
                )
            assert (project / "notes.txt").read_text(encoding="utf-8") == "before"

            write_payload["approved"] = True
            result = await registry.request(
                "alice@example.com", "workspace/write", write_payload
            )
            assert result == {"written": True}
            assert (project / "notes.txt").read_text(encoding="utf-8") == "after"
        finally:
            bridge_task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await bridge_task
