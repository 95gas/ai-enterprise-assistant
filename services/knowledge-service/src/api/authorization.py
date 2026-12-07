from typing import Any

from fastapi import HTTPException

from src.clients.opa import default_opa_enforcer
from src.shared.security.audit import audit_event


async def require_opa_permission(
    user: Any, action: str, resource: dict[str, Any] | None = None
) -> None:
    """Require the configured Rego policy to allow an action."""
    decision = await default_opa_enforcer.check_permission(
        user=user, action=action, resource=resource
    )
    if action.startswith("document:"):
        audit_event(
            "document.authorization",
            actor=getattr(user, "email", ""),
            action=action,
            resource_type="document",
            resource_id=(resource or {}).get("document_id"),
            outcome="allowed" if decision.allowed else "denied",
        )
    if not decision.allowed:
        raise HTTPException(status_code=403, detail=decision.reason)


async def require_upload_permission(
    user: Any, s3_bucket: str, resource_id: str | None = None
) -> None:
    """Require the matching Rego upload permission for a bucket."""
    action = (
        "document:upload_private" if s3_bucket == "users" else "document:upload_common"
    )
    await require_opa_permission(
        user,
        action,
        resource={"document_id": resource_id} if resource_id else None,
    )
