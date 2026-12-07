import asyncio
import importlib.util
from pathlib import Path
from types import SimpleNamespace

_TELEMETRY_PATH = (
    Path(__file__).resolve().parents[3]
    / "packages"
    / "common"
    / "src"
    / "shared"
    / "telemetry.py"
)
_SPEC = importlib.util.spec_from_file_location(
    "askme_common_telemetry_test", _TELEMETRY_PATH
)
assert _SPEC is not None and _SPEC.loader is not None
_TELEMETRY = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_TELEMETRY)


class _Span:
    def __init__(self, name, attributes):
        self.name = name
        self.attributes = dict(attributes)

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def set_attribute(self, key, value):
        self.attributes[key] = value

    def update_name(self, name):
        self.name = name

    def set_status(self, _status):
        pass


class _Tracer:
    def start_as_current_span(self, name, attributes):
        self.span = _Span(name, attributes)
        return self.span


def test_chat_trace_uses_route_template_and_keeps_resource_ids_private():
    async def app(scope, _receive, send):
        scope["route"] = SimpleNamespace(path="/general/v0/chats/{chat_id}/invoke")
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    async def exercise_middleware():
        tracer = _Tracer()
        middleware = _TELEMETRY._FastAPITracingMiddleware(app, tracer)
        sent = []

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            sent.append(message)

        await middleware(
            {
                "type": "http",
                "method": "POST",
                "path": "/general/v0/chats/private-chat-id/invoke",
            },
            receive,
            send,
        )
        return tracer.span, sent

    span, sent = asyncio.run(exercise_middleware())

    assert span.name == "POST /general/v0/chats/{chat_id}/invoke"
    assert span.attributes["http.response.status_code"] == 200
    assert "private-chat-id" not in str(span.attributes)
    assert len(sent) == 2
