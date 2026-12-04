# ruff: noqa: B008
"""User preferences and Google Workspace account lifecycle routes."""

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import RedirectResponse

from src.features.authentication.client import require_user
from src.features.rag.chat.api.dependencies import get_chat_agent
from src.features.rag.chat.api.schemas import (
    GoogleOAuthStartRequest,
    UserPreferencesRequest,
)
from src.features.rag.chat.tools.google_workspace import (
    WorkspaceNotConfigured,
    disconnect_google_account,
    finish_google_oauth,
    get_google_workspace_status,
    get_user_preferences,
    save_user_preferences,
    start_google_oauth,
)

router = APIRouter()


def _db_manager(main_agent):
    return main_agent.get_postgres_connection()


@router.get("/general/v0/settings/preferences")
async def get_preferences(
    user=Depends(require_user), main_agent=Depends(get_chat_agent)
):
    """Load settings for the authenticated application account."""
    return get_user_preferences(_db_manager(main_agent), user.email)


@router.put("/general/v0/settings/preferences")
async def put_preferences(
    body: UserPreferencesRequest,
    user=Depends(require_user),
    main_agent=Depends(get_chat_agent),
):
    """Persist user-controlled settings without accepting unknown fields."""
    try:
        return save_user_preferences(
            _db_manager(main_agent),
            user.email,
            body.model_dump(exclude_none=True),
        )
    except (ValueError, WorkspaceNotConfigured) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/general/v0/settings/google-workspace")
async def google_workspace_status(
    user=Depends(require_user), main_agent=Depends(get_chat_agent)
):
    """Return feature availability and this user's connection state."""
    return get_google_workspace_status(_db_manager(main_agent), user.email)


@router.post("/general/v0/settings/google-workspace/oauth/start")
async def google_workspace_oauth_start(
    body: GoogleOAuthStartRequest,
    user=Depends(require_user),
    main_agent=Depends(get_chat_agent),
):
    """Create a one-use Google OAuth URL for the signed-in application user."""
    try:
        authorization_url = start_google_oauth(
            _db_manager(main_agent), user.email, body.return_to
        )
    except WorkspaceNotConfigured as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {"authorization_url": authorization_url}


@router.get(
    "/general/v0/settings/google-workspace/oauth/callback",
    name="google_workspace_oauth_callback",
)
async def google_workspace_oauth_callback(
    state: str,
    code: str | None = None,
    error: str | None = None,
    main_agent=Depends(get_chat_agent),
):
    """Exchange Google's authorization code and return to the initiating page."""
    try:
        return_to = await finish_google_oauth(
            _db_manager(main_agent), code or "", state, error
        )
    except WorkspaceNotConfigured as exc:
        from urllib.parse import urlencode

        return RedirectResponse(
            url=f"/settings?{urlencode({'google_workspace_error': str(exc)})}",
            status_code=303,
        )
    # A relative redirect keeps the callback tied to this app origin, even when
    # it sits behind the deployment's /api reverse-proxy prefix.
    return RedirectResponse(url=return_to, status_code=303)


@router.delete("/general/v0/settings/google-workspace")
async def google_workspace_disconnect(
    user=Depends(require_user), main_agent=Depends(get_chat_agent)
):
    """Revoke and remove this application's stored Google grant."""
    await disconnect_google_account(_db_manager(main_agent), user.email)
    return {"connected": False}
