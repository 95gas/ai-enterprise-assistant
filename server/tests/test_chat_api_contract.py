from features.rag.chat.api.schemas import ChatInvokeRequest
from features.rag.chat.app import app
from src.api.conversation import ChatInteractionRequest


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
