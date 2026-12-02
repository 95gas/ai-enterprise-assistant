"""Human-in-the-Loop (HITL) approval gates for all mutating/write tools."""

from __future__ import annotations

import hashlib
import inspect
import json
import os
import re
import uuid
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Dict, List, Literal, Optional, Set

from pydantic import BaseModel, Field

WRITE_TOOL_NAMES: Set[str] = {
    "run_code",
}

_MUTATING_TOOL_PATTERN = re.compile(
    r"(?:^|_)(write|save|create|update|delete|remove|send|post|put|patch|compile|record|confirm)(?:_|$)",
    re.IGNORECASE,
)


class HITLRequest(BaseModel):
    approval_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    tool_name: str
    arguments: Dict[str, Any] = Field(default_factory=dict)
    args_hash: str
    user: Optional[str] = None
    chat_id: Optional[str] = None
    status: Literal["pending", "approved", "rejected", "consumed"] = "pending"
    created_at: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    decided_by: Optional[str] = None
    decided_at: Optional[str] = None
    reason: Optional[str] = None


class HITLApprovalRequired(PermissionError):
    """Raised when a write tool requires human approval before execution."""

    def __init__(self, request: HITLRequest) -> None:
        """Initialize the HITLApprovalRequired instance."""
        self.request = request
        self.approval_id = request.approval_id
        super().__init__(
            f"Human approval required for write tool '{request.tool_name}' "
            f"(approval_id={request.approval_id})."
        )


class HITLRejectedError(PermissionError):
    """Raised when a human reviewer rejects a write tool invocation."""

    def __init__(self, request: HITLRequest) -> None:
        """Initialize the HITLRejectedError instance."""
        self.request = request
        self.approval_id = request.approval_id
        reason_suffix = f": {request.reason}" if request.reason else ""
        super().__init__(
            f"Write tool '{request.tool_name}' was rejected "
            f"(approval_id={request.approval_id}){reason_suffix}."
        )


ApprovalCallback = Callable[[HITLRequest], Any]


class HITLGate:
    """Manages HITL approval state and enforcement for write tools."""

    def __init__(
        self,
        approval_callback: Optional[Callable[[HITLRequest], Any]] = None,
        auto_approve: Optional[bool] = None,
    ) -> None:
        """Initialize the HITLGate instance."""
        self._requests: Dict[str, HITLRequest] = {}
        self._approval_callback = approval_callback
        self._auto_approve = auto_approve

    @staticmethod
    def is_write_tool(
        tool_name: str,
        explicit_write_tools: Optional[Set[str]] = None,
    ) -> bool:
        """Return whether write tool."""
        normalized = (tool_name or "").strip().lower()
        if normalized in WRITE_TOOL_NAMES:
            return True
        if explicit_write_tools and normalized in {
            t.lower() for t in explicit_write_tools
        }:
            return True
        return bool(_MUTATING_TOOL_PATTERN.search(normalized))

    @staticmethod
    def _hash_args(arguments: Dict[str, Any]) -> str:
        """Create a stable hash of the approval arguments."""
        serialized = json.dumps(arguments, sort_keys=True, default=str)
        return hashlib.sha256(serialized.encode("utf-8")).hexdigest()[:16]

    def _is_auto_approve_enabled(self) -> bool:
        """Return whether automatic approval is enabled."""
        if self._auto_approve is not None:
            return self._auto_approve
        return os.getenv("HITL_AUTO_APPROVE", "false").strip().lower() in {
            "1",
            "true",
            "yes",
        }

    def _find_matching_request(
        self,
        tool_name: str,
        args_hash: str,
        user: Optional[str],
        chat_id: Optional[str],
        approval_id: Optional[str] = None,
    ) -> Optional[HITLRequest]:
        """Find matching request."""
        if approval_id:
            request = self._requests.get(approval_id)
            if request and (
                request.tool_name == tool_name
                and request.args_hash == args_hash
                and request.user == user
                and request.chat_id == chat_id
            ):
                return request
            return None
        for req in reversed(list(self._requests.values())):
            if (
                req.tool_name == tool_name
                and req.args_hash == args_hash
                and req.user == user
                and req.chat_id == chat_id
                and req.status in {"approved", "rejected"}
            ):
                return req
        return None

    async def require_approval(
        self,
        tool_name: str,
        arguments: Optional[Dict[str, Any]] = None,
        *,
        user: Optional[str] = None,
        chat_id: Optional[str] = None,
        approval_id: Optional[str] = None,
        explicit_user_approval: bool = False,
    ) -> HITLRequest:
        """Enforce HITL approval before executing a write tool."""
        safe_args = arguments or {}
        args_hash = self._hash_args(safe_args)

        existing = self._find_matching_request(
            tool_name=tool_name,
            args_hash=args_hash,
            user=user,
            chat_id=chat_id,
            approval_id=approval_id,
        )
        if existing is not None:
            if existing.status == "approved":
                existing.status = "consumed"
                return existing
            if existing.status == "rejected":
                raise HITLRejectedError(existing)

        req = HITLRequest(
            tool_name=tool_name,
            arguments=safe_args,
            args_hash=args_hash,
            user=user,
            chat_id=chat_id,
        )
        self._requests[req.approval_id] = req

        if not explicit_user_approval and self._is_auto_approve_enabled():
            req.status = "consumed"
            req.decided_by = "auto_approve"
            req.decided_at = datetime.now(timezone.utc).isoformat()
            return req

        if not explicit_user_approval and self._approval_callback is not None:
            decision = self._approval_callback(req)
            if inspect.isawaitable(decision):
                decision = await decision
            if decision:
                req.status = "consumed"
                req.decided_by = user or "callback"
                req.decided_at = datetime.now(timezone.utc).isoformat()
                return req
            req.status = "rejected"
            req.decided_by = user or "callback"
            req.decided_at = datetime.now(timezone.utc).isoformat()
            raise HITLRejectedError(req)

        raise HITLApprovalRequired(req)

    def approve(self, approval_id: str, decided_by: str = "human") -> HITLRequest:
        """Approve a pending request."""
        req = self._requests.get(approval_id)
        if req is None:
            raise KeyError(f"Unknown HITL approval_id: {approval_id}")
        req.status = "approved"
        req.decided_by = decided_by
        req.decided_at = datetime.now(timezone.utc).isoformat()
        return req

    def reject(
        self,
        approval_id: str,
        decided_by: str = "human",
        reason: Optional[str] = None,
    ) -> HITLRequest:
        """Reject a pending request."""
        req = self._requests.get(approval_id)
        if req is None:
            raise KeyError(f"Unknown HITL approval_id: {approval_id}")
        req.status = "rejected"
        req.decided_by = decided_by
        req.decided_at = datetime.now(timezone.utc).isoformat()
        req.reason = reason
        return req

    def get_request(self, approval_id: str) -> Optional[HITLRequest]:
        """Return request."""
        return self._requests.get(approval_id)

    def list_pending(
        self,
        user: Optional[str] = None,
        chat_id: Optional[str] = None,
    ) -> List[HITLRequest]:
        """Return pending approval requests."""
        return [
            req
            for req in self._requests.values()
            if req.status == "pending"
            and (user is None or req.user == user)
            and (chat_id is None or req.chat_id == chat_id)
        ]


default_hitl_gate = HITLGate()
