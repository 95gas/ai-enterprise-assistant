from fastapi import APIRouter, Depends, HTTPException

from src.features.authentication.client import require_user
from src.features.authentication.opa import default_opa_enforcer
from src.features.rag.chat.shared.hitl import default_hitl_gate

router = APIRouter()


@router.get("/hitl/pending")
async def list_pending_hitl(
    chat_id: str | None = None, current_user=Depends(require_user)
):
    """Return pending human-approval requests."""
    decision = await default_opa_enforcer.check_permission(current_user, "chat:read")
    if not decision.allowed:
        raise HTTPException(status_code=403, detail=decision.reason)
    pending = default_hitl_gate.list_pending(user=current_user.email, chat_id=chat_id)
    return {"pending": [req.model_dump() for req in pending]}


@router.post("/hitl/{approval_id}/approve")
async def approve_hitl(approval_id: str, current_user=Depends(require_user)):
    """Approve a pending human-approval request."""
    req = default_hitl_gate.get_request(approval_id)
    if req is None:
        raise HTTPException(status_code=404, detail="HITL approval request not found.")
    if req.user != current_user.email:
        raise HTTPException(status_code=404, detail="HITL approval request not found.")
    decision = await default_opa_enforcer.check_permission(
        current_user,
        "hitl:approve",
        resource={"requested_by": req.user},
    )
    if not decision.allowed:
        raise HTTPException(status_code=403, detail=decision.reason)
    updated = default_hitl_gate.approve(approval_id, decided_by=current_user.email)
    return updated.model_dump()


@router.post("/hitl/{approval_id}/reject")
async def reject_hitl(
    approval_id: str, reason: str | None = None, current_user=Depends(require_user)
):
    """Reject a pending human-approval request."""
    req = default_hitl_gate.get_request(approval_id)
    if req is None:
        raise HTTPException(status_code=404, detail="HITL approval request not found.")
    if req.user != current_user.email:
        raise HTTPException(status_code=404, detail="HITL approval request not found.")
    decision = await default_opa_enforcer.check_permission(
        current_user,
        "hitl:reject",
        resource={"requested_by": req.user},
    )
    if not decision.allowed:
        raise HTTPException(status_code=403, detail=decision.reason)
    updated = default_hitl_gate.reject(
        approval_id, decided_by=current_user.email, reason=reason
    )
    return updated.model_dump()
