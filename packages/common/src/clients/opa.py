"""Open Policy Agent (OPA) RBAC enforcement for AskMe services."""

from __future__ import annotations

import os
import logging
from typing import Any

import httpx
from pydantic import BaseModel

from src.domain.schema.user import User

_audit_logger = logging.getLogger("askme.authorization.audit")


class OPADecision(BaseModel):
    allowed: bool
    reason: str
    policy_path: str = "askme/rbac/allow"
    evaluated_by: str = "opa"


class OPARBACEnforcer:
    """Evaluates RBAC policies through the configured OPA server."""

    def __init__(
        self,
        opa_url: str | None = None,
        timeout_seconds: float = 3.0,
    ) -> None:
        """Initialize the remote OPA enforcer."""
        self.opa_url = (
            opa_url if opa_url is not None else os.getenv("OPA_URL", "")
        ).strip()
        self.timeout_seconds = timeout_seconds

    @staticmethod
    def _normalize_user(user: Any) -> dict[str, Any]:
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

    async def check_permission(
        self,
        user: Any,
        action: str,
        resource: dict[str, Any] | None = None,
    ) -> OPADecision:
        """Check permission."""
        if not self.opa_url:
            return OPADecision(
                allowed=False,
                reason="OPA URL is not configured; authorization denied.",
                evaluated_by="opa_error",
            )

        user_data = self._normalize_user(user)
        payload = {
            "input": {
                "user": user_data,
                "action": action,
                "resource": resource or {},
            }
        }

        try:
            async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                resp = await client.post(self.opa_url, json=payload)
            resp.raise_for_status()
            body = resp.json()
            result = body.get("result") if isinstance(body, dict) else None
            if isinstance(result, bool):
                allowed = result
            elif isinstance(result, dict) and isinstance(result.get("allow"), bool):
                allowed = result["allow"]
            else:
                return OPADecision(
                    allowed=False,
                    reason="OPA returned an invalid authorization decision.",
                    evaluated_by="opa_error",
                )
            if "admin" in user_data.get("groups", []):
                _audit_logger.warning(
                    "Admin authorization evaluated: user=%s action=%s allowed=%s",
                    user_data.get("email", ""),
                    action,
                    allowed,
                )
            return OPADecision(
                allowed=allowed,
                reason="Evaluated by remote OPA server."
                if allowed
                else "Denied by OPA policy.",
                evaluated_by="opa",
            )
        except (httpx.HTTPError, ValueError) as exc:
            return OPADecision(
                allowed=False,
                reason=f"OPA server unavailable (fail-closed): {exc}",
                evaluated_by="opa_error",
            )


default_opa_enforcer = OPARBACEnforcer()
