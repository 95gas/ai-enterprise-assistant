import asyncio

import pytest
from fastapi import WebSocketDisconnect

from src.tools.local_agent_bridge import LocalFilesystemAgentRegistry


class FakeWebSocket:
    def __init__(self, agent_id: str, token: str):
        self.query_params = {"agent_id": agent_id}
        self.headers = {"authorization": f"Bearer {token}"}
        self.incoming = asyncio.Queue()
        self.accepted = False
        self.closed = None

    async def accept(self):
        self.accepted = True

    async def close(self, code: int, reason: str):
        self.closed = (code, reason)

    async def receive_json(self):
        message = await self.incoming.get()
        if message is None:
            raise WebSocketDisconnect()
        return message

    async def send_json(self, message):
        await self.incoming.put(
            {
                "request_id": message["request_id"],
                "result": {
                    "operation": message["operation"],
                    "payload": message["payload"],
                },
            }
        )


def test_agent_token_is_bound_to_its_configured_user(monkeypatch):
    monkeypatch.setenv(
        "FILESYSTEM_AGENT_TOKENS", '{"alice@example.com":"alice-secret"}'
    )
    registry = LocalFilesystemAgentRegistry()

    async def run():
        impostor = FakeWebSocket("bob@example.com", "alice-secret")
        await registry.serve(impostor)
        assert impostor.closed[0] == 4401
        assert not impostor.accepted

        agent = FakeWebSocket("Alice@Example.com", "alice-secret")
        agent.incoming.put_nowait(None)
        await registry.serve(agent)
        assert agent.accepted
        assert agent.closed is None

    asyncio.run(run())


def test_bridge_routes_a_request_to_the_matching_connected_agent(monkeypatch):
    monkeypatch.setenv(
        "FILESYSTEM_AGENT_TOKENS", '{"alice@example.com":"alice-secret"}'
    )
    registry = LocalFilesystemAgentRegistry()
    websocket = FakeWebSocket("alice@example.com", "alice-secret")

    async def run():
        server = asyncio.create_task(registry.serve(websocket))
        for _ in range(10):
            if await registry.is_connected("alice@example.com"):
                break
            await asyncio.sleep(0)

        result = await registry.request(
            "alice@example.com", "workspace/read", {"path": "/workspace/grant-0/a.txt"}
        )
        assert result == {
            "operation": "workspace/read",
            "payload": {"path": "/workspace/grant-0/a.txt"},
        }
        server.cancel()
        with pytest.raises(asyncio.CancelledError):
            await server
        assert not await registry.is_connected("alice@example.com")

    asyncio.run(run())
