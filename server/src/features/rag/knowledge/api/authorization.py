from typing import Any

from fastapi import HTTPException

from src.features.authentication.opa import default_opa_enforcer


async def require_opa_permission(
    user: Any, action: str, resource: dict[str, Any] | None = None
) -> None:
    """Require the configured Rego policy to allow an action."""
    decision = await default_opa_enforcer.check_permission(
        user=user, action=action, resource=resource
    )
    if not decision.allowed:
        raise HTTPException(status_code=403, detail=decision.reason)


async def require_upload_permission(user: Any, s3_bucket: str) -> None:
    """Require the matching Rego upload permission for a bucket."""
    action = (
        "document:upload_private" if s3_bucket == "users" else "document:upload_common"
    )
    await require_opa_permission(user, action)
