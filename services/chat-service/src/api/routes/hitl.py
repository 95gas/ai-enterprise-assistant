from fastapi import APIRouter, Depends, HTTPException

from src.clients.auth import require_user
from src.clients.opa import default_opa_enforcer
from src.shared.hitl import default_hitl_gate
from src.shared.security.audit import audit_event

router = APIRouter()


@router.get("/hitl/pending")
async def list_pending_hitl(
    chat_id: str | None = None, current_user=Depends(require_user)
):
    """Return pending human-approval requests."""
    decision = await default_opa_enforcer.check_permission(current_user, "chat:read")
    if not decision.allowed:
        raise HTTPException(status_code=403, detail=decision.reason)
    groups = set(getattr(current_user, "groups", []) or [])
    can_review_all = bool(groups.intersection({"admin", "hitl_approvers", "approvers"}))
    pending = default_hitl_gate.list_pending(
        user=None if can_review_all else current_user.email, chat_id=chat_id
    )
    return {"pending": [req.model_dump() for req in pending]}


@router.post("/hitl/{approval_id}/approve")
async def approve_hitl(
    approval_id: str,
    allow_all_in_chat: bool = False,
    current_user=Depends(require_user),
):
    """Approve a pending human-approval request."""
    req = default_hitl_gate.get_request(approval_id)
    if req is None:
        raise HTTPException(status_code=404, detail="HITL approval request not found.")
    decision = await default_opa_enforcer.check_permission(
        current_user,
        "hitl:approve",
        resource={"requested_by": req.user},
    )
    if not decision.allowed:
        raise HTTPException(status_code=403, detail=decision.reason)
    try:
        updated = default_hitl_gate.approve(
            approval_id,
            decided_by=current_user.email,
            allow_all_in_chat=allow_all_in_chat,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail="Approval is no longer pending.") from exc
    audit_event(
        "hitl.decision",
        actor=current_user.email,
        action="approve",
        resource_type="hitl_request",
        resource_id=approval_id,
        details={
            "requested_by": req.user,
            "tool_name": req.tool_name,
            "allow_all_in_chat": updated.allow_all_in_chat,
            "arguments_hash": req.args_hash,
            "chat_id": req.chat_id,
        },
    )
    return updated.model_dump()


@router.post("/hitl/{approval_id}/reject")
async def reject_hitl(
    approval_id: str, reason: str | None = None, current_user=Depends(require_user)
):
    """Reject a pending human-approval request."""
    req = default_hitl_gate.get_request(approval_id)
    if req is None:
        raise HTTPException(status_code=404, detail="HITL approval request not found.")
    decision = await default_opa_enforcer.check_permission(
        current_user,
        "hitl:reject",
        resource={"requested_by": req.user},
    )
    if not decision.allowed:
        raise HTTPException(status_code=403, detail=decision.reason)
    try:
        updated = default_hitl_gate.reject(
            approval_id, decided_by=current_user.email, reason=reason
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail="Approval is no longer pending.") from exc
    audit_event(
        "hitl.decision",
        actor=current_user.email,
        action="reject",
        resource_type="hitl_request",
        resource_id=approval_id,
        outcome="rejected",
        details={
            "requested_by": req.user,
            "tool_name": req.tool_name,
            "arguments_hash": req.args_hash,
            "chat_id": req.chat_id,
        },
    )
    return updated.model_dump()
