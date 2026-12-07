import pytest
from fastapi import HTTPException
from starlette.requests import Request

from src.clients import auth


def _request_with_cookie(cookie: str) -> Request:
    return Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/general/v0/docs",
            "headers": [(b"cookie", cookie.encode())],
            "query_string": b"",
            "server": ("test", 80),
            "client": ("127.0.0.1", 1234),
            "scheme": "http",
        }
    )


@pytest.mark.asyncio
async def test_require_user_forwards_access_cookie_as_bearer(monkeypatch):
    observed = {}

    class Response:
        status_code = 401
        is_error = False

    class Client:
        def __init__(self, **_kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def get(self, _url, *, headers):
            observed.update(headers)
            return Response()

    monkeypatch.setattr(auth.httpx, "AsyncClient", Client)

    with pytest.raises(HTTPException) as error:
        await auth.require_user(_request_with_cookie("access_token=test-token"))

    assert error.value.status_code == 401
    assert observed["Authorization"] == "Bearer test-token"
