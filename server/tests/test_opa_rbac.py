import asyncio
from typing import ClassVar

import httpx

from src.domain.schema.user import User, UserPermissions
from src.features.authentication import opa as opa_module
from src.features.authentication.opa import OPARBACEnforcer


def _make_user(email="alice@askme.local", groups=None, upload_common=False):
    return User(
        id=email,
        password="",
        email=email,
        name="Alice",
        groups=groups or ["engineering"],
        domain="local",
        permissions=UserPermissions(
            upload_common=upload_common,
            upload_private=True,
        ),
        last_login="2026-01-01 00:00:00",
        tot_token_limit=10000,
        tot_limit_reset_period="month",
        expiring_date_trial="2100/01/01 00:00:00",
    )


class _FakeResponse:
    def __init__(self, body):
        self.body = body

    def raise_for_status(self):
        return None

    def json(self):
        return self.body


class _FakeAsyncClient:
    response_body: ClassVar[dict] = {"result": True}
    request: ClassVar[dict | None] = None

    def __init__(self, **kwargs):
        self.kwargs = kwargs

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return None

    async def post(self, url, json):
        type(self).request = {"url": url, "json": json}
        return _FakeResponse(type(self).response_body)


def test_remote_opa_receives_normalized_input_and_returns_decision(monkeypatch):
    monkeypatch.setattr(opa_module.httpx, "AsyncClient", _FakeAsyncClient)
    _FakeAsyncClient.response_body = {"result": True}
    enforcer = OPARBACEnforcer(opa_url="http://opa:8181/v1/data/askme/rbac/allow")
    user = _make_user(groups=["web-search-enabled"])

    decision = asyncio.run(enforcer.check_permission(user, "tool:web_search"))

    assert decision.allowed is True
    assert decision.evaluated_by == "opa"
    assert _FakeAsyncClient.request == {
        "url": "http://opa:8181/v1/data/askme/rbac/allow",
        "json": {
            "input": {
                "user": {
                    "id": user.id,
                    "email": user.email,
                    "groups": ["web-search-enabled"],
                    "permissions": {
                        "upload_common": False,
                        "upload_private": True,
                        "app_name": False,
                    },
                },
                "action": "tool:web_search",
                "resource": {},
            }
        },
    }


def test_remote_opa_denials_and_allow_object_are_respected(monkeypatch):
    monkeypatch.setattr(opa_module.httpx, "AsyncClient", _FakeAsyncClient)
    enforcer = OPARBACEnforcer(opa_url="http://opa:8181/v1/data/askme/rbac/allow")
    user = _make_user()

    _FakeAsyncClient.response_body = {"result": False}
    denied = asyncio.run(enforcer.check_permission(user, "tool:web_search"))
    assert denied.allowed is False
    assert denied.evaluated_by == "opa"

    _FakeAsyncClient.response_body = {"result": {"allow": True}}
    allowed = asyncio.run(enforcer.check_permission(user, "chat:invoke"))
    assert allowed.allowed is True
    assert allowed.evaluated_by == "opa"


def test_missing_opa_url_fails_closed():
    enforcer = OPARBACEnforcer(opa_url="")

    decision = asyncio.run(enforcer.check_permission(_make_user(), "chat:invoke"))

    assert decision.allowed is False
    assert decision.evaluated_by == "opa_error"


def test_invalid_remote_decision_fails_closed(monkeypatch):
    monkeypatch.setattr(opa_module.httpx, "AsyncClient", _FakeAsyncClient)
    _FakeAsyncClient.response_body = {"result": "yes"}
    enforcer = OPARBACEnforcer(opa_url="http://opa:8181/v1/data/askme/rbac/allow")

    decision = asyncio.run(enforcer.check_permission(_make_user(), "chat:invoke"))

    assert decision.allowed is False
    assert decision.evaluated_by == "opa_error"


def test_remote_opa_failure_fails_closed(monkeypatch):
    class _UnavailableClient(_FakeAsyncClient):
        async def post(self, _url, json):
            raise httpx.ConnectError("OPA unavailable")

    monkeypatch.setattr(opa_module.httpx, "AsyncClient", _UnavailableClient)
    enforcer = OPARBACEnforcer(opa_url="http://opa:8181/v1/data/askme/rbac/allow")

    decision = asyncio.run(enforcer.check_permission(_make_user(), "chat:invoke"))

    assert decision.allowed is False
    assert decision.evaluated_by == "opa_error"
