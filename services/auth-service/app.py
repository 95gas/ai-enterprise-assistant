"""Standalone FastAPI service for database authentication and RBAC identities."""

import json
import os
import asyncio
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, EmailStr, SecretStr

from src.shared.telemetry import configure_fastapi_metrics
from src.features.authentication.jwt_manager import jwt_manager
from src.features.authentication.errors import AuthenticationError, UserNotFoundError
from src.features.authentication.manager import AuthService
from src.features.authentication.opa import default_opa_enforcer
from config.settings import SettingsManager
from src.shared.security.login_throttle import (
    LoginThrottled,
    default_login_throttle,
)
import redis.exceptions

settings = SettingsManager.get_instance().get_settings()


PORT = int(os.getenv("AUTH_SERVICE_PORT", "8000"))
auth_service = AuthService()


class LoginRequest(BaseModel):
    email: EmailStr
    password: SecretStr


class AuthorizeRequest(BaseModel):
    action: str
    resource: dict = {}


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Initialize and clean up authentication service resources."""
    yield


app = FastAPI(
    title="Authentication Service",
    description="Database login, bearer token issuance, and RBAC identity lookup.",
    version="1.0.0",
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.system.allowed_origins or ["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
configure_fastapi_metrics(app, "auth-service")


async def require_user(request: Request):
    """Authenticate the request and return the current user."""
    email = jwt_manager.authenticate_request(request)
    try:
        user = auth_service.get_user(email)
    except UserNotFoundError as exc:
        raise HTTPException(
            status_code=401, detail="Invalid or expired credentials."
        ) from exc
    if user is None:
        raise HTTPException(status_code=401, detail="Invalid or expired credentials.")
    return user


@app.get("/")
async def healthcheck():
    """Return the application health status."""
    return {"service": "auth-service", "status": "running"}


@app.get("/healthcheck")
async def health():
    """Return the authentication service health status."""
    return {"healthcheck": "AUTH SERVICE OK"}


@app.post("/login")
async def login(body: LoginRequest, request: Request):
    """Authenticate a user and issue a session token."""
    client_ip = request.client.host if request.client else "unknown"
    try:
        await asyncio.to_thread(default_login_throttle.check, body.email, client_ip)
    except LoginThrottled as exc:
        raise HTTPException(
            status_code=429,
            detail="Too many login attempts. Try again later.",
            headers={"Retry-After": str(exc.retry_after)},
        ) from exc
    except redis.exceptions.RedisError as exc:
        raise HTTPException(
            status_code=503, detail="Authentication protection is unavailable."
        ) from exc

    try:
        user = auth_service.authenticate_user(
            body.email, body.password.get_secret_value()
        )
    except Exception as exc:
        if isinstance(exc, AuthenticationError):
            try:
                await asyncio.to_thread(
                    default_login_throttle.record_failure, body.email, client_ip
                )
            except redis.exceptions.RedisError as redis_exc:
                raise HTTPException(
                    status_code=503,
                    detail="Authentication protection is unavailable.",
                ) from redis_exc
        detail, status_code = auth_service.handle_login_exceptions(body.email, exc)
        raise HTTPException(status_code=status_code, detail=detail["message"]) from exc

    try:
        await asyncio.to_thread(default_login_throttle.record_success, body.email, client_ip)
    except redis.exceptions.RedisError as exc:
        raise HTTPException(
            status_code=503, detail="Authentication protection is unavailable."
        ) from exc

    return {
        "user": json.loads(user.to_json()),
        "token": jwt_manager.generate_jwt(user=user.email, issuer="auth-service"),
    }


@app.get("/me")
async def get_current_user(user=Depends(require_user)):
    """Return current user."""
    return json.loads(user.to_json())


@app.get("/verify")
async def verify_token(user=Depends(require_user)):
    """Validate the supplied authentication token."""
    return {
        "active": True,
        "user": json.loads(user.to_json()),
        "groups": user.groups,
        "permissions": user.permissions.model_dump(),
    }


@app.post("/authorize")
async def authorize_action(body: AuthorizeRequest, user=Depends(require_user)):
    """Authorize action."""
    decision = await default_opa_enforcer.check_permission(
        user=user,
        action=body.action,
        resource=body.resource,
    )
    if not decision.allowed:
        raise HTTPException(status_code=403, detail=decision.reason)
    return decision.model_dump()


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "src.features.authentication.app:app",
        host="0.0.0.0",
        port=PORT,
        reload=False,
        log_level="info",
    )
