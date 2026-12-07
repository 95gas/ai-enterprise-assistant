from __future__ import annotations

import hashlib
import inspect
import json
import os
import re
import threading
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, Literal, Protocol

from pydantic import BaseModel, Field

WRITE_TOOL_NAMES: set[str] = {"run_code"}
_MUTATING_TOOL_PATTERN = re.compile(
    r"(?:^|_)(write|save|create|update|delete|remove|send|reply|forward|post|put|patch|compile|record|confirm|append|insert|modify|trash|copy|move|rename|share|grant|revoke|publish|upload|import|export|batch|execute|run|archive|unarchive|star|unstar|label|add|replace|submit|close|complete|clear|edit|set|cancel|configure|enable|disable|register|install|sync|duplicate)(?:_|$)",
    re.IGNORECASE,
)


class HITLRequest(BaseModel):
    approval_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    tool_name: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    args_hash: str
    user: str | None = None
    chat_id: str | None = None
    status: Literal["pending", "approved", "rejected", "consumed"] = "pending"
    created_at: str = Field(
        default_factory=lambda: datetime.now(UTC).isoformat()
    )
    decided_by: str | None = None
    decided_at: str | None = None
    reason: str | None = None
    allow_all_in_chat: bool = False


class HITLStore(Protocol):
    def get(self, approval_id: str) -> HITLRequest | None:
        """Load an approval request by ID, or return None when absent."""
        ...

    def save(self, request: HITLRequest) -> None:
        """Persist an approval request."""
        ...

    def decide(
        self,
        approval_id: str,
        status: Literal["approved", "rejected"],
        decided_by: str,
        reason: str | None = None,
        allow_all_in_chat: bool = False,
    ) -> HITLRequest | None:
        """Atomically record one approval or rejection for a pending request."""
        ...

    def consume_approved(
        self,
        approval_id: str,
        tool_name: str,
        args_hash: str,
        user: str | None,
        chat_id: str | None,
    ) -> HITLRequest | None:
        """Atomically consume a matching approved request, if available."""
        ...

    def list_pending(
        self, user: str | None = None, chat_id: str | None = None
    ) -> list[HITLRequest]:
        """List pending requests optionally filtered by user and chat."""
        ...

    def has_chat_tool_grant(self, user: str, chat_id: str, tool_name: str) -> bool:
        """Return whether this user allowed this tool for this chat."""
        ...


class InMemoryHITLStore:
    def __init__(self) -> None:
        """Create an in-memory store for approval requests."""
        self._requests: dict[str, HITLRequest] = {}
        self._chat_tool_grants: set[tuple[str, str, str]] = set()
        self._lock = threading.Lock()

    def get(self, approval_id: str) -> HITLRequest | None:
        """Return the request with this ID, if present."""
        return self._requests.get(approval_id)

    def save(self, request: HITLRequest) -> None:
        """Store or replace an approval request by its ID."""
        self._requests[request.approval_id] = request

    def decide(
        self,
        approval_id: str,
        status: Literal["approved", "rejected"],
        decided_by: str,
        reason: str | None = None,
        allow_all_in_chat: bool = False,
    ) -> HITLRequest | None:
        """Make a one-time decision on a pending request."""
        with self._lock:
            request = self._requests.get(approval_id)
            if (
                request is None
                or request.status != "pending"
                or not decided_by
            ):
                return None
            request.status = status
            request.decided_by = decided_by
            request.decided_at = datetime.now(UTC).isoformat()
            request.reason = reason
            request.allow_all_in_chat = allow_all_in_chat
            if allow_all_in_chat and request.user and request.chat_id:
                self._chat_tool_grants.add(
                    (request.user, request.chat_id, request.tool_name)
                )
            return request

    def consume_approved(
        self,
        approval_id: str,
        tool_name: str,
        args_hash: str,
        user: str | None,
        chat_id: str | None,
    ) -> HITLRequest | None:
        """Consume the request only if its approval and context still match."""
        request = self.get(approval_id)
        if (
            request is None
            or request.status != "approved"
            or request.tool_name != tool_name
            or request.args_hash != args_hash
            or request.user != user
            or request.chat_id != chat_id
        ):
            return None
        request.status = "consumed"
        self.save(request)
        return request

    def list_pending(
        self, user: str | None = None, chat_id: str | None = None
    ) -> list[HITLRequest]:
        """Return pending requests matching the optional user and chat filters."""
        return [
            request
            for request in self._requests.values()
            if request.status == "pending"
            and (user is None or request.user == user)
            and (chat_id is None or request.chat_id == chat_id)
        ]

    def has_chat_tool_grant(self, user: str, chat_id: str, tool_name: str) -> bool:
        return (user, chat_id, tool_name) in self._chat_tool_grants


class RedisHITLStore:
    """Redis-backed approval store for deployments with multiple workers."""

    def __init__(self, client: Any, key_prefix: str = "hitl:") -> None:
        """Configure Redis storage and the key prefix used for approval records."""
        self._client = client
        self._key_prefix = key_prefix

    def get(self, approval_id: str) -> HITLRequest | None:
        """Load and validate an approval request from Redis."""
        payload = self._client.get(f"{self._key_prefix}{approval_id}")
        return HITLRequest.model_validate_json(payload) if payload else None

    def _chat_tool_grant_key(self, user: str, chat_id: str, tool_name: str) -> str:
        binding = json.dumps([user, chat_id, tool_name], separators=(",", ":"))
        digest = hashlib.sha256(binding.encode("utf-8")).hexdigest()
        return f"{self._key_prefix}chat-grant:{digest}"

    def save(self, request: HITLRequest) -> None:
        """Serialize and save an approval request in Redis."""
        self._client.set(
            f"{self._key_prefix}{request.approval_id}",
            request.model_dump_json(),
        )

    def decide(
        self,
        approval_id: str,
        status: Literal["approved", "rejected"],
        decided_by: str,
        reason: str | None = None,
        allow_all_in_chat: bool = False,
    ) -> HITLRequest | None:
        """Atomically decide a pending request with Redis optimistic locking."""
        from redis.exceptions import WatchError

        key = f"{self._key_prefix}{approval_id}"
        with self._client.pipeline() as transaction:
            while True:
                try:
                    transaction.watch(key)
                    payload = transaction.get(key)
                    if not payload:
                        transaction.unwatch()
                        return None
                    request = HITLRequest.model_validate_json(payload)
                    if (
                        request.status != "pending"
                        or not decided_by
                    ):
                        transaction.unwatch()
                        return None
                    request.status = status
                    request.decided_by = decided_by
                    request.decided_at = datetime.now(UTC).isoformat()
                    request.reason = reason
                    request.allow_all_in_chat = allow_all_in_chat
                    transaction.multi()
                    transaction.set(key, request.model_dump_json())
                    if allow_all_in_chat and request.user and request.chat_id:
                        transaction.set(
                            self._chat_tool_grant_key(
                                request.user, request.chat_id, request.tool_name
                            ),
                            "1",
                            ex=30 * 24 * 60 * 60,
                        )
                    transaction.execute()
                    return request
                except WatchError:
                    continue
                finally:
                    transaction.reset()

    def consume_approved(
        self,
        approval_id: str,
        tool_name: str,
        args_hash: str,
        user: str | None,
        chat_id: str | None,
    ) -> HITLRequest | None:
        """Atomically consume a matching approved request using Redis transactions."""
        from redis.exceptions import WatchError

        key = f"{self._key_prefix}{approval_id}"
        with self._client.pipeline() as transaction:
            while True:
                try:
                    transaction.watch(key)
                    payload = transaction.get(key)
                    if not payload:
                        transaction.unwatch()
                        return None
                    request = HITLRequest.model_validate_json(payload)
                    if (
                        request.status != "approved"
                        or request.tool_name != tool_name
                        or request.args_hash != args_hash
                        or request.user != user
                        or request.chat_id != chat_id
                    ):
                        transaction.unwatch()
                        return None
                    request.status = "consumed"
                    transaction.multi()
                    transaction.set(key, request.model_dump_json())
                    transaction.execute()
                    return request
                except WatchError:
                    continue
                finally:
                    transaction.reset()

    def list_pending(
        self, user: str | None = None, chat_id: str | None = None
    ) -> list[HITLRequest]:
        """List pending Redis requests matching the optional user and chat filters."""
        requests = []
        for key in self._client.scan_iter(f"{self._key_prefix}*"):
            if key.startswith(f"{self._key_prefix}chat-grant:"):
                continue
            payload = self._client.get(key)
            if not payload:
                continue
            request = HITLRequest.model_validate_json(payload)
            if (
                request.status == "pending"
                and (user is None or request.user == user)
                and (chat_id is None or request.chat_id == chat_id)
            ):
                requests.append(request)
        return requests

    def has_chat_tool_grant(self, user: str, chat_id: str, tool_name: str) -> bool:
        return bool(
            self._client.get(self._chat_tool_grant_key(user, chat_id, tool_name))
        )


class HITLApprovalRequired(PermissionError):
    def __init__(self, request: HITLRequest) -> None:
        """Create an exception carrying the request that needs user approval."""
        self.request = request
        self.approval_id = request.approval_id
        super().__init__(
            f"Human approval required for write tool '{request.tool_name}' "
            f"(approval_id={request.approval_id})."
        )


class HITLRejectedError(PermissionError):
    def __init__(self, request: HITLRequest) -> None:
        """Create an exception carrying the rejected approval request."""
        self.request = request
        self.approval_id = request.approval_id
        reason_suffix = f": {request.reason}" if request.reason else ""
        super().__init__(
            f"Write tool '{request.tool_name}' was rejected "
            f"(approval_id={request.approval_id}){reason_suffix}."
        )


ApprovalCallback = Callable[[HITLRequest], Any]


class HITLGate:
    def __init__(
        self,
        approval_callback: ApprovalCallback | None = None,
        auto_approve: bool | None = None,
        store: HITLStore | None = None,
    ) -> None:
        """Configure approval callbacks, automatic approval, and request storage."""
        self.store = store or InMemoryHITLStore()
        self._approval_callback = approval_callback
        self._auto_approve = auto_approve

    @staticmethod
    def is_write_tool(
        tool_name: str, explicit_write_tools: set[str] | None = None
    ) -> bool:
        """Identify tools that mutate data and therefore require approval."""
        normalized = (tool_name or "").strip().lower()
        if normalized in WRITE_TOOL_NAMES:
            return True
        if explicit_write_tools and normalized in {
            t.lower() for t in explicit_write_tools
        }:
            return True
        return bool(_MUTATING_TOOL_PATTERN.search(normalized))

    @staticmethod
    def _hash_args(arguments: dict[str, Any]) -> str:
        """Create a stable digest used to bind approvals to tool arguments."""
        serialized = json.dumps(arguments, sort_keys=True, default=str)
        return hashlib.sha256(serialized.encode("utf-8")).hexdigest()[:16]

    def _is_auto_approve_enabled(self) -> bool:
        """Resolve the auto-approval setting from configuration or environment."""
        if self._auto_approve is not None:
            return self._auto_approve
        return os.getenv("HITL_AUTO_APPROVE", "false").strip().lower() in {
            "1",
            "true",
            "yes",
        }

    async def require_approval(
        self,
        tool_name: str,
        arguments: dict[str, Any] | None = None,
        *,
        user: str | None = None,
        chat_id: str | None = None,
        approval_id: str | None = None,
        explicit_user_approval: bool = False,
        approval_hash: str | None = None,
    ) -> HITLRequest:
        """Validate or create approval for a tool invocation and its arguments."""
        safe_args = arguments or {}
        args_hash = approval_hash or self._hash_args(safe_args)
        if approval_id:
            consumed = self.store.consume_approved(
                approval_id, tool_name, args_hash, user, chat_id
            )
            if consumed is not None:
                return consumed
        if (
            user
            and chat_id
            and self.store.has_chat_tool_grant(user, chat_id, tool_name)
        ):
            return HITLRequest(
                tool_name=tool_name,
                arguments=safe_args,
                args_hash=args_hash,
                user=user,
                chat_id=chat_id,
                status="consumed",
                decided_by="chat_allow_all",
            )
        existing = self.store.get(approval_id) if approval_id else None
        if existing is not None and (
            existing.tool_name != tool_name
            or existing.args_hash != args_hash
            or existing.user != user
            or existing.chat_id != chat_id
        ):
            existing = None
        if existing is not None and existing.status == "rejected":
            raise HITLRejectedError(existing)

        request = HITLRequest(
            tool_name=tool_name,
            arguments=safe_args,
            args_hash=args_hash,
            user=user,
            chat_id=chat_id,
        )
        self.store.save(request)

        if not explicit_user_approval and self._is_auto_approve_enabled():
            request.status = "consumed"
            request.decided_by = "auto_approve"
            request.decided_at = datetime.now(UTC).isoformat()
            self.store.save(request)
            return request
        if not explicit_user_approval and self._approval_callback is not None:
            decision = self._approval_callback(request)
            if inspect.isawaitable(decision):
                decision = await decision
            request.status = "consumed" if decision else "rejected"
            request.decided_by = user or "callback"
            request.decided_at = datetime.now(UTC).isoformat()
            self.store.save(request)
            if decision:
                return request
            raise HITLRejectedError(request)
        raise HITLApprovalRequired(request)

    def approve(
        self,
        approval_id: str,
        decided_by: str = "human",
        allow_all_in_chat: bool = False,
    ) -> HITLRequest:
        """Mark an existing approval request as approved."""
        request = self.store.decide(
            approval_id,
            "approved",
            decided_by,
            allow_all_in_chat=allow_all_in_chat,
        )
        if request is None:
            raise ValueError("Request is missing or no longer pending.")
        return request

    def reject(
        self,
        approval_id: str,
        decided_by: str = "human",
        reason: str | None = None,
    ) -> HITLRequest:
        """Mark an existing approval request as rejected with an optional reason."""
        request = self.store.decide(approval_id, "rejected", decided_by, reason)
        if request is None:
            raise ValueError("Request is missing or no longer pending.")
        return request

    def get_request(self, approval_id: str) -> HITLRequest | None:
        """Retrieve an approval request by ID."""
        return self.store.get(approval_id)

    def list_pending(
        self, user: str | None = None, chat_id: str | None = None
    ) -> list[HITLRequest]:
        """List pending requests for an optional user and chat."""
        return self.store.list_pending(user=user, chat_id=chat_id)


def _default_hitl_gate() -> HITLGate:
    """Create the configured approval gate, using the shared Redis service when available."""
    redis_url = os.getenv("HITL_REDIS_URL")
    redis_host = os.getenv("REDIS_HOST")
    if not redis_url and not redis_host:
        return HITLGate()
    import redis

    if redis_url:
        client = redis.Redis.from_url(redis_url, decode_responses=True)
    else:
        client = redis.Redis(
            host=redis_host,
            port=int(os.getenv("REDIS_PORT", "6379")),
            password=os.getenv("REDIS_PASSWORD") or None,
            db=int(os.getenv("HITL_REDIS_DB", "4")),
            decode_responses=True,
        )
    return HITLGate(store=RedisHITLStore(client))


default_hitl_gate = _default_hitl_gate()
