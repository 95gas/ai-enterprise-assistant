import asyncio
import json

from features.rag.chat.api.schemas import ChatInvokeRequest
from features.rag.chat.app import app
from flask import Flask
from src.api.conversation import (
    ChatInteractionRequest,
    _parse_chat_interaction_request,
    handle_streaming_response,
)
from src.features.rag.chat.schemas.schemas import AgentProgress


def test_chat_endpoints_are_registered_by_the_application():
    """Keep the standalone chat service's public route contract registered."""
    registered_routes = {
        (method, route.path)
        for route in app.routes
        for method in getattr(route, "methods", ())
    }

    assert {
        ("GET", "/"),
        ("GET", "/healthcheck"),
        ("POST", "/login"),
        ("GET", "/login"),
        ("POST", "/logout"),
        ("GET", "/general/v0/user_token"),
        ("GET", "/general/v0/chats"),
        ("POST", "/general/v0/chats"),
        ("GET", "/general/v0/chats/{chat_id}"),
        ("PATCH", "/general/v0/chats/{chat_id}"),
        ("DELETE", "/general/v0/chats/{chat_id}"),
        ("POST", "/general/v0/chats/{chat_id}/message-feedback"),
        ("POST", "/general/v0/chats/{chat_id}/invoke"),
        ("POST", "/general/v0/chats/{chat_id}/invoke/stream"),
        ("GET", "/hitl/pending"),
        ("POST", "/hitl/{approval_id}/approve"),
        ("POST", "/hitl/{approval_id}/reject"),
    } <= registered_routes


def test_chat_invoke_does_not_expose_a_workflow_selector():
    """Ensure chat requests do not accept an obsolete workflow selector."""
    fastapi_request = ChatInvokeRequest(
        invoke="chat",
        user_question="How does this work?",
    )
    flask_request = ChatInteractionRequest(
        invoke="chat",
        selected_language="en",
        user_question="How does this work?",
        internal_knowledge=False,
    )

    assert "workflow" not in fastapi_request.model_dump()
    assert not hasattr(flask_request, "workflow")
    assert _parse_chat_interaction_request(
        {
            "invoke": "chat",
            "selected_language": "en",
            "user_question": "How does this work?",
            "internal_knowledge": False,
            "workflow": "legacy-workflow",
        }
    ) == flask_request


def test_stream_handler_skips_progress_events_before_final_answer(monkeypatch):
    """Progress event classes from the chat service must be recognized."""
    progress = AgentProgress(
        id="event-1",
        phase="start",
        tool_name="reasoning",
        label="Reasoning",
        message="Understanding your request",
        language="en",
    )

    async def response_generator():
        yield progress, 200
        yield {"answer": "Hello!", "sources": [], "metadata": {}}, 200

    monkeypatch.setattr(
        "src.api.conversation.redact_document_sources",
        lambda response, _redactor: response,
    )
    flask_app = Flask(__name__)
    with flask_app.app_context():
        body, status = asyncio.run(
            handle_streaming_response(
                response_generator(),
                "chat-1",
                None,
                None,
                None,
                "hello",
                check_final_output=False,
            )
        )

    assert status == 200
    assert json.loads(body)["answer"] == "Hello!"
