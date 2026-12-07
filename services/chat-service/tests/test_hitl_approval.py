import asyncio
from concurrent.futures import ThreadPoolExecutor

import pytest

from src.shared.hitl.gate import (
    HITLApprovalRequired,
    HITLGate,
    HITLRequest,
    InMemoryHITLStore,
)


def _pending_request(user: str = "requester@example.com") -> HITLRequest:
    return HITLRequest(
        approval_id="approval-1",
        tool_name="send_email",
        arguments={"to": "recipient@example.com"},
        args_hash="hash",
        user=user,
        chat_id="chat-1",
    )


def test_requester_can_approve_own_request():
    gate = HITLGate(store=InMemoryHITLStore())
    gate.store.save(_pending_request())

    request = gate.approve("approval-1", decided_by="requester@example.com")

    assert request.status == "approved"
    assert request.decided_by == "requester@example.com"


def test_authorized_reviewer_can_decide_another_users_request():
    gate = HITLGate(store=InMemoryHITLStore())
    gate.store.save(_pending_request())

    request = gate.approve("approval-1", decided_by="approver@example.com")

    assert request.status == "approved"
    assert request.decided_by == "approver@example.com"
    assert request.decided_at


def test_decision_is_one_time_under_concurrent_requests():
    gate = HITLGate(store=InMemoryHITLStore())
    gate.store.save(_pending_request())

    def decide(index: int) -> bool:
        try:
            gate.approve("approval-1", decided_by=f"reviewer-{index}@example.com")
            return True
        except ValueError:
            return False

    with ThreadPoolExecutor(max_workers=8) as executor:
        results = list(executor.map(decide, range(8)))

    assert sum(results) == 1


def test_approved_code_task_reuses_the_exact_reviewed_task():
    gate = HITLGate(store=InMemoryHITLStore())
    args = {"task": "reviewed task", "request_summary": "Write a small script"}

    async def request_approval():
        await gate.require_approval(
            "run_code_agent",
            args,
            user="requester@example.com",
            chat_id="chat-1",
            explicit_user_approval=True,
            approval_hash="stable-request-hash",
        )

    with pytest.raises(HITLApprovalRequired) as pending:
        asyncio.run(request_approval())

    gate.approve(pending.value.approval_id, decided_by="requester@example.com")
    resumed = asyncio.run(
        gate.require_approval(
            "run_code_agent",
            {"task": "regenerated, different task"},
            user="requester@example.com",
            chat_id="chat-1",
            approval_id=pending.value.approval_id,
            explicit_user_approval=True,
            approval_hash="stable-request-hash",
        )
    )

    assert resumed.arguments["task"] == "reviewed task"
    assert resumed.status == "consumed"

    with pytest.raises(HITLApprovalRequired):
        asyncio.run(
            gate.require_approval(
                "run_code_agent",
                {"task": "next task"},
                user="requester@example.com",
                chat_id="chat-1",
                explicit_user_approval=True,
                approval_hash="stable-request-hash",
            )
        )


def test_allow_all_grant_is_limited_to_same_user_chat_and_tool():
    gate = HITLGate(store=InMemoryHITLStore())

    async def request_approval():
        await gate.require_approval(
            "run_code_agent",
            {"task": "first task"},
            user="requester@example.com",
            chat_id="chat-1",
            explicit_user_approval=True,
        )

    with pytest.raises(HITLApprovalRequired) as pending:
        asyncio.run(request_approval())
    gate.approve(
        pending.value.approval_id,
        decided_by="requester@example.com",
        allow_all_in_chat=True,
    )

    allowed = asyncio.run(
        gate.require_approval(
            "run_code_agent",
            {"task": "another task"},
            user="requester@example.com",
            chat_id="chat-1",
            explicit_user_approval=True,
        )
    )
    assert allowed.decided_by == "chat_allow_all"

    with pytest.raises(HITLApprovalRequired):
        asyncio.run(
            gate.require_approval(
                "run_code_agent",
                {"task": "different chat"},
                user="requester@example.com",
                chat_id="chat-2",
                explicit_user_approval=True,
            )
        )

    with pytest.raises(HITLApprovalRequired):
        asyncio.run(
            gate.require_approval(
                "write_file",
                {"path": "notes.txt"},
                user="requester@example.com",
                chat_id="chat-1",
                explicit_user_approval=True,
            )
        )
