import pytest
from fastapi import HTTPException
from starlette.requests import Request

from src.security.jwt_manager import JWTAuthManager


def _request_with_token(token: str) -> Request:
    return Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/internal/execute",
            "headers": [(b"authorization", f"Bearer {token}".encode())],
            "query_string": b"",
            "server": ("test", 80),
            "client": ("127.0.0.1", 1234),
            "scheme": "http",
        }
    )


def test_internal_temporal_endpoints_require_temporal_issuer(tmp_path):
    manager = JWTAuthManager(secret_key_path=tmp_path / "jwt.key")
    manager.configured_secret = "unit-test-secret-with-enough-entropy"
    temporal_secret = "dedicated-temporal-activity-secret"
    temporal_token = manager.generate_jwt(
        "worker", issuer="temporal_orchestrator", signing_secret=temporal_secret
    )
    user_token = manager.generate_jwt(
        "user", issuer="auth-service", signing_secret=temporal_secret  # gitleaks:allow -- test passes a local variable, not a credential literal
    )

    assert (
        manager.authenticate_request(
            _request_with_token(temporal_token),
            expected_issuer="temporal_orchestrator",
            verification_secret=temporal_secret,
        )
        == "worker"
    )
    with pytest.raises(HTTPException) as error:
        manager.authenticate_request(
            _request_with_token(user_token),
            expected_issuer="temporal_orchestrator",
            verification_secret=temporal_secret,
        )
    assert error.value.status_code == 403
