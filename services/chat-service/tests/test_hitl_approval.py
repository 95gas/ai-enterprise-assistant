from concurrent.futures import ThreadPoolExecutor

from src.shared.hitl.gate import HITLGate, HITLRequest, InMemoryHITLStore


def _pending_request(user: str = "requester@example.com") -> HITLRequest:
    return HITLRequest(
        approval_id="approval-1",
        tool_name="send_email",
        arguments={"to": "recipient@example.com"},
        args_hash="hash",
        user=user,
        chat_id="chat-1",
    )


def test_requester_cannot_approve_own_request():
    gate = HITLGate(store=InMemoryHITLStore())
    gate.store.save(_pending_request())

    try:
        gate.approve("approval-1", decided_by="requester@example.com")
    except ValueError:
        pass
    else:
        raise AssertionError("Requester must not approve their own request")

    assert gate.get_request("approval-1").status == "pending"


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
