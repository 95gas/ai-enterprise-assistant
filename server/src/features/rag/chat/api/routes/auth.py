import os

import httpx
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse

from src.features.authentication.client import require_user
from src.features.rag.chat.api.common import logger
from src.features.rag.chat.api.schemas import LoginRequest

router = APIRouter()


@router.post("/login")
async def login(body: LoginRequest):
    """Authenticate a user and create a session."""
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
        return response.json()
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
    return user.to_json()


@router.post("/logout")
async def logout(user=Depends(require_user)):
    """End the current user session."""
    logger.info(f"User {user.email} logged out.")
    return JSONResponse(status_code=204, content=None)
