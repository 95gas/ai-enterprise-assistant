import json
import os

import httpx
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse, Response

from src.clients.auth import require_user
from src.features.rag.chat.api.common import logger
from src.features.rag.chat.api.schemas import LoginRequest

router = APIRouter()


@router.post("/login")
async def login(body: LoginRequest):
    """Authenticate a user and issue the browser's HttpOnly access cookie."""
    auth_service_url = os.getenv("AUTH_SERVICE_URL", "http://localhost:8003")
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.post(
                f"{auth_service_url.rstrip('/')}/login",
                json=body.model_dump(),
            )
        if response.status_code == 401:
            raise HTTPException(status_code=401, detail="Invalid email or password.")
        response.raise_for_status()
        result = response.json()
        token = result.get("token")
        user = result.get("user")
        if not isinstance(token, str) or not isinstance(user, dict):
            raise HTTPException(
                status_code=502, detail="Authentication service returned an invalid session."
            )

        output = JSONResponse(content=user)
        output.set_cookie(
            key=os.getenv("AUTH_COOKIE_NAME", "access_token"),
            value=token,
            max_age=int(os.getenv("AUTH_COOKIE_MAX_AGE", "5184000")),
            httponly=True,
            secure=os.getenv("AUTH_COOKIE_SECURE", "true").lower() == "true",
            samesite="lax",
            path="/",
        )
        return output
    except HTTPException:
        raise
    except httpx.HTTPError as exc:
        logger.error(f"Authentication service request failed: {exc}")
        raise HTTPException(
            status_code=503, detail="Authentication service unavailable."
        ) from exc


@router.get("/login")
async def get_logged_in(user=Depends(require_user)):
    """Return logged in."""
    return json.loads(user.to_json())


@router.post("/logout")
async def logout(user=Depends(require_user)):
    """Clear the browser's access cookie."""
    logger.info(f"User {user.email} logged out.")
    response = Response(status_code=204)
    response.delete_cookie(
        key=os.getenv("AUTH_COOKIE_NAME", "access_token"), path="/", httponly=True
    )
    return response
