"""Open Policy Agent (OPA) RBAC enforcement for AskMe services."""

from __future__ import annotations

import os
from typing import Any, Dict, Iterable, List, Optional

import httpx
from fastapi import Depends, HTTPException
from pydantic import BaseModel

from src.domain.schema.user import User

TOOL_ACCESS_GROUPS = {
    "tool:web_search": {"web-search-enabled", "demo-full-access"},
    "tool:doc_search": {"document-search-enabled", "demo-full-access"},
}


class OPADecision(BaseModel):
    allowed: bool
    reason: str
    policy_path: str = "askme/rbac/allow"
    evaluated_by: str = "local"


class OPARBACEnforcer:
    """Evaluates RBAC policies against an OPA server or local Rego-equivalent rules."""

    def __init__(
        self,
        opa_url: Optional[str] = None,
        enabled: Optional[bool] = None,
        fail_closed: Optional[bool] = None,
        timeout_seconds: float = 3.0,
    ) -> None:
        """Initialize the OPARBACEnforcer instance."""
        self.opa_url = (
            opa_url if opa_url is not None else os.getenv("OPA_URL", "")
        ).strip()
        if enabled is None:
            self.enabled = os.getenv("OPA_ENABLED", "true").strip().lower() in {
                "1",
                "true",
                "yes",
            }
        else:
            self.enabled = enabled
        if fail_closed is None:
            self.fail_closed = os.getenv("OPA_FAIL_CLOSED", "true").strip().lower() in {
                "1",
                "true",
                "yes",
            }
        else:
            self.fail_closed = fail_closed
        self.timeout_seconds = timeout_seconds

    @staticmethod
    def _normalize_user(user: Any) -> Dict[str, Any]:
        """Normalize user."""
        if isinstance(user, User):
            return {
                "id": user.id,
                "email": user.email,
                "groups": list(user.groups or []),
                "permissions": user.permissions.model_dump()
                if user.permissions
                else {},
            }
        if isinstance(user, dict):
            return {
                "id": user.get("id", ""),
                "email": user.get("email", ""),
                "groups": list(user.get("groups") or []),
                "permissions": dict(user.get("permissions") or {}),
            }
        perms = getattr(user, "permissions", None)
        return {
            "id": getattr(user, "id", ""),
            "email": getattr(user, "email", ""),
            "groups": list(getattr(user, "groups", []) or []),
            "permissions": perms.model_dump()
            if hasattr(perms, "model_dump")
            else dict(perms or {}),
        }

    @staticmethod
    def evaluate_local(
        user_data: Dict[str, Any],
        action: str,
        resource: Optional[Dict[str, Any]] = None,
    ) -> OPADecision:
        """Evaluate the authorization policy locally."""
        groups = set(user_data.get("groups") or [])
        permissions = user_data.get("permissions") or {}
        email = str(user_data.get("email") or "").strip()
        res = resource or {}

        if "admin" in groups:
            return OPADecision(
                allowed=True, reason="Allowed by admin group.", evaluated_by="local"
            )

        if action in {"chat:invoke", "chat:read", "chat:write", "chat:delete"}:
            if email:
                return OPADecision(
                    allowed=True,
                    reason="Authenticated chat user.",
                    evaluated_by="local",
                )
            return OPADecision(
                allowed=False,
                reason="Missing authenticated user email.",
                evaluated_by="local",
            )

        if action in TOOL_ACCESS_GROUPS:
            allowed = bool(groups & TOOL_ACCESS_GROUPS[action])
            return OPADecision(
                allowed=allowed,
                reason="Tool access granted by policy group."
                if allowed
                else "Missing tool access policy group.",
                evaluated_by="local",
            )

        if action == "document:upload_common":
            allowed = bool(permissions.get("upload_common", False))
            return OPADecision(
                allowed=allowed,
                reason="upload_common permission granted."
                if allowed
                else "Missing upload_common permission.",
                evaluated_by="local",
            )

        if action == "document:upload_private":
            allowed = bool(permissions.get("upload_private", False))
            return OPADecision(
                allowed=allowed,
                reason="upload_private permission granted."
                if allowed
                else "Missing upload_private permission.",
                evaluated_by="local",
            )

        if action in {"document:read", "document:delete"}:
            visibility_groups = set(res.get("visibility_groups") or [])
            if not visibility_groups:
                return OPADecision(
                    allowed=bool(email),
                    reason="No visibility restriction.",
                    evaluated_by="local",
                )
            if groups & visibility_groups:
                return OPADecision(
                    allowed=True,
                    reason="User group matches resource visibility.",
                    evaluated_by="local",
                )
            return OPADecision(
                allowed=False,
                reason="User lacks required visibility group.",
                evaluated_by="local",
            )

        if action in {"hitl:approve", "hitl:reject"}:
            if groups & {"admin", "hitl_approvers", "approvers"}:
                return OPADecision(
                    allowed=True,
                    reason="Allowed by HITL approver role.",
                    evaluated_by="local",
                )
            if email and res.get("requested_by") == email:
                return OPADecision(
                    allowed=True,
                    reason="Allowed for requesting user.",
                    evaluated_by="local",
                )
            return OPADecision(
                allowed=False,
                reason="User is not authorized to decide this HITL request.",
                evaluated_by="local",
            )

        return OPADecision(
            allowed=False,
            reason=f"Denied by default for action '{action}'.",
            evaluated_by="local",
        )

    async def check_permission(
        self,
        user: Any,
        action: str,
        resource: Optional[Dict[str, Any]] = None,
    ) -> OPADecision:
        """Check permission."""
        if not self.enabled:
            return OPADecision(
                allowed=True, reason="OPA RBAC disabled.", evaluated_by="bypass"
            )

        user_data = self._normalize_user(user)
        payload = {
            "input": {
                "user": user_data,
                "action": action,
                "resource": resource or {},
            }
        }

        if self.opa_url:
            try:
                async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                    resp = await client.post(self.opa_url, json=payload)
                resp.raise_for_status()
                body = resp.json()
                result = body.get("result", False)
                allowed = (
                    bool(result.get("allow", False))
                    if isinstance(result, dict)
                    else bool(result)
                )
                return OPADecision(
                    allowed=allowed,
                    reason="Evaluated by remote OPA server."
                    if allowed
                    else "Denied by OPA policy.",
                    evaluated_by="opa",
                )
            except Exception as exc:
                if self.fail_closed:
                    return OPADecision(
                        allowed=False,
                        reason=f"OPA server unavailable (fail-closed): {exc}",
                        evaluated_by="opa_error",
                    )

        return self.evaluate_local(user_data, action, resource)


default_opa_enforcer = OPARBACEnforcer()


def require_opa_permission(action: str):
    """FastAPI dependency factory enforcing OPA RBAC for an action."""
    from src.features.authentication.client import require_user

    async def _dependency(user: User = Depends(require_user)) -> User:
        """Create a FastAPI dependency that enforces the authorization policy."""
        decision = await default_opa_enforcer.check_permission(user=user, action=action)
        if not decision.allowed:
            raise HTTPException(status_code=403, detail=decision.reason)
        return user

    return _dependency
