import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from src.features.rag.knowledge.api import authorization


def test_upload_permission_uses_bucket_specific_opa_action(monkeypatch):
    calls = []

    async def fake_check_permission(user, action, resource=None):
        calls.append((user, action, resource))
        return SimpleNamespace(allowed=True, reason="allowed")

    monkeypatch.setattr(
        authorization.default_opa_enforcer,
        "check_permission",
        fake_check_permission,
    )
    user = object()

    asyncio.run(authorization.require_upload_permission(user, "users"))
    asyncio.run(authorization.require_upload_permission(user, "shared"))

    assert calls == [
        (user, "document:upload_private", None),
        (user, "document:upload_common", None),
    ]


def test_upload_permission_denial_is_forbidden(monkeypatch):
    async def deny(*_args, **_kwargs):
        return SimpleNamespace(allowed=False, reason="Denied by OPA policy.")

    monkeypatch.setattr(authorization.default_opa_enforcer, "check_permission", deny)

    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(authorization.require_upload_permission(object(), "shared"))

    assert exc_info.value.status_code == 403
    assert exc_info.value.detail == "Denied by OPA policy."


def test_helm_policy_copy_matches_the_policy_loaded_by_compose():
    repository_root = Path(__file__).resolve().parents[2]
    compose_policy = repository_root / "server/config/opa/rbac.rego"
    helm_policy = (
        repository_root / "deploy/helm/ai-enterprise-assistant/files/rbac.rego"
    )

    assert helm_policy.read_text(encoding="utf-8") == compose_policy.read_text(
        encoding="utf-8"
    )
