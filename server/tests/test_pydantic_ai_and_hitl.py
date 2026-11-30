import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import BaseModel
from pydantic_ai.models.test import TestModel

from src.common.models.pydantic_ai_adapter import (
    build_pydantic_ai_model,
    to_pydantic_ai_messages,
)
from src.services.chat.agents.base_agent import BaseAgentWorkflow
from src.services.chat.hitl import HITLApprovalRequired, HITLGate, HITLRejectedError


class DummyStructured(BaseModel):
    answer: str


class DummyDBManager:
    pass


def test_pydantic_ai_adapter_preserves_model_and_converts_messages():
    model = TestModel()
    assert build_pydantic_ai_model(model) is model

    msgs = to_pydantic_ai_messages([
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": "hello"},
    ])
    assert len(msgs) == 2


def test_base_agent_workflow_runs_with_pydantic_ai_test_model(tmp_path, monkeypatch):
    monkeypatch.setattr("src.services.chat.workflows.base.STORAGE_CHATS", tmp_path)
    gate = HITLGate(auto_approve=False)
    wf = BaseAgentWorkflow(
        llm=TestModel(custom_output_text="pydantic-ai-ok"),
        helper_llm=TestModel(),
        provider="openai",
        db_manager=DummyDBManager(),
        chat_id="chat-test-1",
        user="alice@askme.local",
        hitl_gate=gate,
    )

    result = asyncio.run(wf._complete(prompt="Say hello", label="TEST"))
    assert result == "pydantic-ai-ok"


def test_hitl_gates_block_unapproved_write_tools_and_allow_after_approval(tmp_path, monkeypatch):
    monkeypatch.setattr("src.services.chat.workflows.base.STORAGE_CHATS", tmp_path)
    gate = HITLGate(auto_approve=False)
    wf = BaseAgentWorkflow(
        llm=TestModel(),
        helper_llm=TestModel(),
        provider="openai",
        db_manager=DummyDBManager(),
        chat_id="chat-hitl-1",
        user="alice@askme.local",
        hitl_gate=gate,
    )

    state = {"recorded_notes": {}, "content": "Draft report"}

    # 1. record_note requires HITL approval
    with pytest.raises(HITLApprovalRequired) as exc_info:
        asyncio.run(wf.record_note(state=state, note_title="pref", note_content="concise"))
    approval_id = exc_info.value.approval_id
    assert gate.list_pending(user="alice@askme.local")

    # 2. Approve and retry -> succeeds
    gate.approve(approval_id, decided_by="reviewer@askme.local")
    msg = asyncio.run(wf.record_note(state=state, note_title="pref", note_content="concise"))
    assert "recorded" in msg.lower()
    assert state["recorded_notes"]["pref"] == "concise"

    # 3. delete_note rejected -> raises HITLRejectedError
    with pytest.raises(HITLApprovalRequired) as del_exc:
        asyncio.run(wf.delete_note(state=state, note_title="pref"))
    gate.reject(del_exc.value.approval_id, decided_by="reviewer@askme.local", reason="keep note")
    with pytest.raises(HITLRejectedError):
        asyncio.run(wf.delete_note(state=state, note_title="pref"))
    assert "pref" in state["recorded_notes"]

    # 4. write_document and save_document require HITL approval
    with pytest.raises(HITLApprovalRequired):
        asyncio.run(wf.write_document(state=state, content="Report body"))
    with pytest.raises(HITLApprovalRequired):
        asyncio.run(wf.save_document(state=state, filename="report.md"))
