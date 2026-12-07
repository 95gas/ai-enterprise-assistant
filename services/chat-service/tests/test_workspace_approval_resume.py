import asyncio

import pytest
from src.features.rag.chat.agents.specialists import run_workspace_specialist

from src.shared.hitl.gate import HITLApprovalRequired, HITLGate, InMemoryHITLStore


class _Factory:
    def build(self, *args, **kwargs):
        return object()

    async def run_agent(self, *args, **kwargs):
        raise AssertionError("An approved Workspace call must not be reselected.")

    def output(self, result):
        return result


class _WorkspaceMCP:
    def __init__(self, hitl_gate):
        self.hitl_gate = hitl_gate
        self.calls = []

    async def call_tool(self, tool_name, arguments, *, approval_id, chat_id):
        self.calls.append((tool_name, arguments, approval_id, chat_id))
        return "The approved email content."


class _Reporter:
    def start(self, *args, **kwargs):
        return "progress-1"

    def complete(self, *args, **kwargs):
        pass

    def error(self, *args, **kwargs):
        pass

    def awaiting_approval(self, *args, **kwargs):
        pass


def test_workspace_resume_reuses_exact_approved_tool_and_arguments():
    gate = HITLGate(store=InMemoryHITLStore())
    arguments = {"message_id": "message-123", "format": "full"}

    async def request_approval():
        await gate.require_approval(
            "gmail_get_message_content",
            arguments,
            user="user@example.com",
            chat_id="chat-1",
            explicit_user_approval=True,
        )

    with pytest.raises(HITLApprovalRequired) as pending:
        asyncio.run(request_approval())
    gate.approve(pending.value.approval_id, decided_by="reviewer@example.com")

    workspace_mcp = _WorkspaceMCP(gate)
    tools = [
        {
            "name": "gmail_get_message_content",
            "description": "Read a Gmail message body",
            "input_schema": {"type": "object"},
        }
    ]
    result = asyncio.run(
        run_workspace_specialist(
            _Factory(),
            workspace_mcp,
            tools,
            "What was my latest email?",
            [],
            "user@example.com",
            "chat-1",
            pending.value.approval_id,
            _Reporter(),
        )
    )

    assert workspace_mcp.calls == [
        (
            "gmail_get_message_content",
            arguments,
            pending.value.approval_id,
            "chat-1",
        )
    ]
    assert "The approved email content." in result
