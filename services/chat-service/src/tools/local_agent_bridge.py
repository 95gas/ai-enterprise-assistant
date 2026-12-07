"""Authenticated outbound WebSocket bridge to a user's local workspace agent."""

from __future__ import annotations

import asyncio
import hmac
import json
import os
import uuid
from typing import Any

from fastapi import WebSocket, WebSocketDisconnect


class LocalFilesystemAgentRegistry:
    """Multiplex filesystem requests over one outbound connection per user agent."""

    def __init__(self) -> None:
        self._connections: dict[str, WebSocket] = {}
        self._pending: dict[str, tuple[str, asyncio.Future[dict[str, Any]]]] = {}
        self._lock = asyncio.Lock()

    async def is_connected(self, agent_id: str) -> bool:
        async with self._lock:
            return agent_id.strip().casefold() in self._connections

    async def serve(self, websocket: WebSocket) -> None:
        """Authenticate, register, and service replies from one local agent."""
        agent_id = (websocket.query_params.get("agent_id") or "").strip().casefold()
        try:
            configured_tokens = json.loads(os.getenv("FILESYSTEM_AGENT_TOKENS", "{}"))
        except json.JSONDecodeError:
            configured_tokens = {}
        expected_token = (
            configured_tokens.get(agent_id, "")
            if isinstance(configured_tokens, dict)
            else ""
        )
        authorization = websocket.headers.get("authorization", "")
        supplied_token = authorization.removeprefix("Bearer ")
        if (
            not agent_id
            or not isinstance(expected_token, str)
            or not expected_token
            or not hmac.compare_digest(supplied_token, expected_token)
        ):
            await websocket.close(
                code=4401, reason="Filesystem agent authentication failed."
            )
            return

        await websocket.accept()
        async with self._lock:
            previous = self._connections.get(agent_id)
            self._connections[agent_id] = websocket
        if previous is not None and previous is not websocket:
            await previous.close(
                code=4001, reason="Replaced by a newer agent connection."
            )

        try:
            while True:
                message = await websocket.receive_json()
                request_id = str(message.get("request_id", ""))
                async with self._lock:
                    pending = self._pending.get(request_id)
                if pending is None or pending[0] != agent_id:
                    continue
                future = pending[1]
                if future.done():
                    continue
                if message.get("error"):
                    error = str(message.get("error"))[:1000]
                    error_type = message.get("error_type")
                    exception_type = {
                        "FileNotFoundError": FileNotFoundError,
                        "NotADirectoryError": NotADirectoryError,
                        "IsADirectoryError": IsADirectoryError,
                        "PermissionError": PermissionError,
                        "ValueError": ValueError,
                    }.get(error_type, RuntimeError)
                    future.set_exception(exception_type(error))
                else:
                    response = message.get("result")
                    if not isinstance(response, dict):
                        future.set_exception(
                            TypeError(
                                "Local filesystem agent returned an invalid result."
                            )
                        )
                    else:
                        future.set_result(response)
        except WebSocketDisconnect:
            pass
        finally:
            async with self._lock:
                if self._connections.get(agent_id) is websocket:
                    self._connections.pop(agent_id, None)
                for request_id, (pending_agent, future) in list(self._pending.items()):
                    if pending_agent == agent_id and not future.done():
                        future.set_exception(
                            RuntimeError("Local filesystem agent disconnected.")
                        )
                        self._pending.pop(request_id, None)

    async def request(
        self, agent_id: str, operation: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        """Send one workspace operation to the connected user's local agent."""
        normalized_agent_id = agent_id.strip().casefold()
        request_id = str(uuid.uuid4())
        loop = asyncio.get_running_loop()
        future: asyncio.Future[dict[str, Any]] = loop.create_future()
        async with self._lock:
            websocket = self._connections.get(normalized_agent_id)
            if websocket is None:
                raise RuntimeError(
                    "No local filesystem agent is connected for this user. "
                    "Start the AskMe local filesystem Docker agent."
                )
            self._pending[request_id] = (normalized_agent_id, future)
        try:
            await websocket.send_json(
                {
                    "request_id": request_id,
                    "operation": operation,
                    "payload": payload,
                }
            )
            result = await asyncio.wait_for(future, timeout=90)
            return result
        finally:
            async with self._lock:
                self._pending.pop(request_id, None)


local_filesystem_agent_registry = LocalFilesystemAgentRegistry()
