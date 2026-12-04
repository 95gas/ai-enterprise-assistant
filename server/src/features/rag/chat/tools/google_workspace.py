"""Google Workspace OAuth storage and per-user MCP client bridge."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import os
import re
import secrets
import shlex
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, ClassVar
from urllib.parse import quote, urlencode

import httpx
from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import delete

from config.settings import SettingsManager
from src.features.rag.chat.shared.hitl.gate import (
    HITLGate,
)
from src.shared.connectors.postgres.models import (
    GoogleWorkspaceAccountRecord,
    GoogleWorkspaceOAuthStateRecord,
    UserPreferencesRecord,
)

logger = logging.getLogger(__name__)
settings = SettingsManager.get_instance().get_settings()

# Scope set mirrors google_workspace_mcp's full-service scope map. The server
# still validates each tool's own scopes; asking for the complete set here
# prevents silently enabling tools the user did not authorize.
GOOGLE_WORKSPACE_SCOPES = (
    "openid",
    "https://www.googleapis.com/auth/userinfo.email",
    "https://www.googleapis.com/auth/userinfo.profile",
    "https://www.googleapis.com/auth/calendar",
    "https://www.googleapis.com/auth/calendar.readonly",
    "https://www.googleapis.com/auth/calendar.events",
    "https://www.googleapis.com/auth/drive",
    "https://www.googleapis.com/auth/drive.readonly",
    "https://www.googleapis.com/auth/drive.file",
    "https://www.googleapis.com/auth/documents.readonly",
    "https://www.googleapis.com/auth/documents",
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.send",
    "https://www.googleapis.com/auth/gmail.compose",
    "https://www.googleapis.com/auth/gmail.modify",
    "https://www.googleapis.com/auth/gmail.labels",
    "https://www.googleapis.com/auth/gmail.settings.basic",
    "https://www.googleapis.com/auth/chat.messages.readonly",
    "https://www.googleapis.com/auth/chat.messages",
    "https://www.googleapis.com/auth/chat.spaces",
    "https://www.googleapis.com/auth/chat.spaces.readonly",
    "https://www.googleapis.com/auth/chat.memberships.readonly",
    "https://www.googleapis.com/auth/spreadsheets.readonly",
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/forms.body",
    "https://www.googleapis.com/auth/forms.body.readonly",
    "https://www.googleapis.com/auth/forms.responses.readonly",
    "https://www.googleapis.com/auth/presentations",
    "https://www.googleapis.com/auth/presentations.readonly",
    "https://www.googleapis.com/auth/tasks",
    "https://www.googleapis.com/auth/tasks.readonly",
    "https://www.googleapis.com/auth/contacts",
    "https://www.googleapis.com/auth/contacts.readonly",
    "https://www.googleapis.com/auth/contacts.other.readonly",
    "https://www.googleapis.com/auth/cse",
    "https://www.googleapis.com/auth/script.projects",
    "https://www.googleapis.com/auth/script.projects.readonly",
    "https://www.googleapis.com/auth/script.deployments",
    "https://www.googleapis.com/auth/script.deployments.readonly",
    "https://www.googleapis.com/auth/script.processes",
    "https://www.googleapis.com/auth/script.metrics",
    "https://www.googleapis.com/auth/script.external_request",
    "https://www.googleapis.com/auth/script.scriptapp",
)

_MUTATING_ACTION = re.compile(
    r"(?:^|_)(?:write|save|create|update|delete|remove|send|reply|forward|post|put|patch|"
    r"append|insert|modify|trash|copy|move|rename|share|grant|revoke|publish|"
    r"upload|import|export|batch_update|execute|run|archive|unarchive|"
    r"star|unstar|label|add|replace|submit|close|complete|clear|edit|set|cancel|"
    r"configure|enable|disable|register|install|sync|duplicate)(?:_|$)",
    re.IGNORECASE,
)
_READ_ACTION = re.compile(
    r"^(?:search|list|get|read|find|query|check|lookup|describe|download|"
    r"export|retrieve|fetch|inspect|validate|preview|count|discover)(?:_|$)",
    re.IGNORECASE,
)
_GMAIL_CONTENT_READ = re.compile(
    r"(?:^|_)(?:get|read|fetch|download|retrieve)(?:_[a-z0-9]+)*_"
    r"(?:gmail_)?(?:message|thread|attachment|content|body)(?:_|$)|"
    r"(?:^|_)get_(?:gmail_)?(?:message|thread|attachment)_content(?:_|$)",
    re.IGNORECASE,
)
_REAUTH_ERROR_MARKERS = (
    "invalid_grant",
    "token has been expired or revoked",
    "refresh token is invalid",
    "credentials have been revoked",
    "insufficient authentication scopes",
    "missing required scope",
    "authorization has expired",
    "no credentials found",
    "no valid credentials",
    "please authenticate",
    "authentication required",
    "reauthentication required",
    "unauthorized",
)


def _reauthentication_required(message: str) -> bool:
    lowered = message.casefold()
    return any(marker in lowered for marker in _REAUTH_ERROR_MARKERS)


class WorkspaceNotConfigured(ValueError):
    pass


def workspace_feature_enabled() -> bool:
    """Return whether the deployment administrator enabled the integration."""
    return bool(settings.system.enable_google_workspace)


def _oauth_configured() -> bool:
    if not (
        workspace_feature_enabled()
        and os.getenv("GOOGLE_OAUTH_CLIENT_ID")
        and os.getenv("GOOGLE_OAUTH_CLIENT_SECRET")
        and os.getenv("GOOGLE_WORKSPACE_REDIRECT_URI")
    ):
        return False
    try:
        _fernet()
        return True
    except WorkspaceNotConfigured:
        return False


def _fernet() -> Fernet:
    key = os.getenv("GOOGLE_WORKSPACE_TOKEN_ENCRYPTION_KEY", "").strip()
    if not key:
        raise WorkspaceNotConfigured(
            "Google Workspace token encryption is not configured."
        )
    try:
        return Fernet(key.encode())
    except (ValueError, TypeError) as exc:
        raise WorkspaceNotConfigured(
            "GOOGLE_WORKSPACE_TOKEN_ENCRYPTION_KEY must be a Fernet key."
        ) from exc


def _repository_rows(db_manager: Any, user_email: str):
    """Yield the preference and connected-account rows in one transaction."""
    with db_manager.session() as session:
        prefs = session.get(UserPreferencesRecord, user_email)
        account = session.get(GoogleWorkspaceAccountRecord, user_email)
        return dict(prefs.preferences or {}) if prefs else {}, account


def get_google_workspace_status(db_manager: Any, user_email: str) -> dict[str, Any]:
    """Return non-secret integration state for one application user."""
    prefs, account = _repository_rows(db_manager, user_email)
    configured = _oauth_configured()
    return {
        "available": configured,
        "enabled": bool(configured and prefs.get("google_workspace_enabled", False)),
        "connected": bool(account and account.google_email),
        "google_email": account.google_email if account else None,
    }


def get_user_preferences(db_manager: Any, user_email: str) -> dict[str, Any]:
    """Load user preferences, including Google Workspace opt-in."""
    with db_manager.session() as session:
        record = session.get(UserPreferencesRecord, user_email)
        return dict(record.preferences or {}) if record else {}


def save_user_preferences(
    db_manager: Any, user_email: str, preferences: dict[str, Any]
) -> dict[str, Any]:
    """Update only supported preference keys for the authenticated user."""
    supported = {"ui_language", "google_workspace_enabled"}
    unknown = set(preferences) - supported
    if unknown:
        raise ValueError(f"Unsupported preference(s): {', '.join(sorted(unknown))}")
    if "ui_language" in preferences and preferences["ui_language"] not in {
        "en",
        "it",
        "zh",
    }:
        raise ValueError("ui_language must be one of: en, it, zh.")
    if "google_workspace_enabled" in preferences:
        enabled = preferences["google_workspace_enabled"]
        if not isinstance(enabled, bool):
            raise ValueError("google_workspace_enabled must be a boolean.")
        if enabled and not workspace_feature_enabled():
            raise WorkspaceNotConfigured(
                "Google Workspace is disabled by the deployment administrator."
            )

    with db_manager.session() as session:
        record = session.get(UserPreferencesRecord, user_email)
        if record is None:
            record = UserPreferencesRecord(user_email=user_email, preferences={})
            session.add(record)
        merged = dict(record.preferences or {})
        merged.update(preferences)
        record.preferences = merged
        session.flush()
        return dict(record.preferences)


def _get_credentials(db_manager: Any, user_email: str) -> tuple[str, dict[str, Any]]:
    """Decrypt one user's Google grant and return its canonical email."""
    with db_manager.session() as session:
        record = session.get(GoogleWorkspaceAccountRecord, user_email)
        if record is None:
            raise WorkspaceNotConfigured("Connect a Google account to continue.")
        try:
            stored = json.loads(
                _fernet().decrypt(record.encrypted_credentials.encode()).decode()
            )
        except (InvalidToken, json.JSONDecodeError, UnicodeDecodeError) as exc:
            logger.exception("Stored Workspace credentials cannot be decrypted.")
            raise WorkspaceNotConfigured(
                "Stored Google credentials are unavailable; reconnect the account."
            ) from exc
        if not isinstance(stored, dict) or (
            stored.get("owner_email") != user_email
            or stored.get("google_email") != record.google_email
            or not isinstance(stored.get("credentials"), dict)
        ):
            raise WorkspaceNotConfigured(
                "Stored Google credentials do not match this account; reconnect Google."
            )
        return record.google_email, stored["credentials"]


def _save_credentials(
    db_manager: Any, user_email: str, google_email: str, credentials: dict[str, Any]
) -> None:
    """Encrypt and persist OAuth material without exposing it in API responses."""
    encrypted = _fernet().encrypt(
        json.dumps(
            {
                "owner_email": user_email,
                "google_email": google_email,
                "credentials": credentials,
            },
            separators=(",", ":"),
        ).encode()
    ).decode()
    with db_manager.session() as session:
        record = session.get(GoogleWorkspaceAccountRecord, user_email)
        if record is None:
            raise WorkspaceNotConfigured("The Google account was disconnected.")
        record.google_email = google_email
        record.encrypted_credentials = encrypted


def start_google_oauth(
    db_manager: Any, user_email: str, return_to: str = "/settings"
) -> str:
    """Create a one-use OAuth state and build the Google consent URL."""
    if not _oauth_configured():
        raise WorkspaceNotConfigured(
            "Google Workspace OAuth is not configured by the administrator."
        )
    preferences = get_user_preferences(db_manager, user_email)
    if not preferences.get("google_workspace_enabled", False):
        raise WorkspaceNotConfigured("Enable Google Workspace before connecting.")
    if not return_to.startswith("/") or return_to.startswith("//"):
        return_to = "/settings"

    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode()).digest()
    ).rstrip(b"=").decode()
    client_id = os.environ["GOOGLE_OAUTH_CLIENT_ID"]
    redirect_uri = os.environ["GOOGLE_WORKSPACE_REDIRECT_URI"]
    params = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": " ".join(GOOGLE_WORKSPACE_SCOPES),
        "access_type": "offline",
        "prompt": "consent select_account",
        "include_granted_scopes": "true",
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    with db_manager.session() as session:
        session.add(
            GoogleWorkspaceOAuthStateRecord(
                state=state,
                user_email=user_email,
                code_verifier=verifier,
                return_to=return_to,
                created_at=datetime.now(UTC),
            )
        )
    return "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode(params)


async def finish_google_oauth(
    db_manager: Any, code: str, state: str, error: str | None = None
) -> str:
    """Validate and consume OAuth state, exchange code, and store the grant."""
    now = datetime.now(UTC)
    with db_manager.session() as session:
        record = session.get(GoogleWorkspaceOAuthStateRecord, state)
        if record is None:
            raise WorkspaceNotConfigured("Google OAuth state is invalid or expired.")
        if (now - record.created_at.replace(tzinfo=UTC)) > timedelta(minutes=10):
            session.delete(record)
            raise WorkspaceNotConfigured("Google OAuth state is invalid or expired.")
        user_email = record.user_email
        verifier = record.code_verifier
        return_to = record.return_to
        session.delete(record)
    if error:
        raise WorkspaceNotConfigured("Google account connection was cancelled.")
    if not _oauth_configured():
        raise WorkspaceNotConfigured("Google Workspace OAuth is not configured.")
    if not get_user_preferences(db_manager, user_email).get(
        "google_workspace_enabled", False
    ):
        raise WorkspaceNotConfigured(
            "Google Workspace was disabled before authorization completed."
        )

    async with httpx.AsyncClient(timeout=20) as client:
        token_response = await client.post(
            "https://oauth2.googleapis.com/token",
            data={
                "code": code,
                "client_id": os.environ["GOOGLE_OAUTH_CLIENT_ID"],
                "client_secret": os.environ["GOOGLE_OAUTH_CLIENT_SECRET"],
                "redirect_uri": os.environ["GOOGLE_WORKSPACE_REDIRECT_URI"],
                "grant_type": "authorization_code",
                "code_verifier": verifier,
            },
        )
        if token_response.is_error:
            logger.warning("Google OAuth token exchange failed: %s", token_response.status_code)
            raise WorkspaceNotConfigured("Google sign-in failed; please try again.")
        token_payload = token_response.json()
        profile_response = await client.get(
            "https://openidconnect.googleapis.com/v1/userinfo",
            headers={"Authorization": f"Bearer {token_payload['access_token']}"},
        )
        if profile_response.is_error:
            raise WorkspaceNotConfigured("Unable to verify the connected Google account.")
        profile = profile_response.json()

    google_email = str(profile.get("email", "")).strip().lower()
    if not google_email or not profile.get("email_verified", True):
        raise WorkspaceNotConfigured("Google did not return a verified email address.")
    expires_in = int(token_payload.get("expires_in", 3600))
    credentials = {
        "token": token_payload.get("access_token"),
        "refresh_token": token_payload.get("refresh_token"),
        "token_uri": "https://oauth2.googleapis.com/token",
        "client_id": os.environ["GOOGLE_OAUTH_CLIENT_ID"],
        "client_secret": os.environ["GOOGLE_OAUTH_CLIENT_SECRET"],
        "scopes": token_payload.get("scope", "").split() or list(GOOGLE_WORKSPACE_SCOPES),
        "expiry": (now + timedelta(seconds=expires_in)).replace(tzinfo=None).isoformat(),
    }
    if not credentials["refresh_token"]:
        # Google only returns a refresh token on consent; replacing an account
        # grant without one would make later refresh behavior unreliable.
        previous_email = None
        previous = None
        try:
            previous_email, previous = _get_credentials(db_manager, user_email)
        except WorkspaceNotConfigured:
            pass
        if (
            previous
            and previous_email == google_email
            and previous.get("refresh_token")
        ):
            credentials["refresh_token"] = previous["refresh_token"]
        else:
            raise WorkspaceNotConfigured(
                "Google did not issue a refresh token. Disconnect the account and reconnect."
            )

    with db_manager.session() as session:
        account = session.get(GoogleWorkspaceAccountRecord, user_email)
        encrypted = _fernet().encrypt(
            json.dumps(
                {
                    "owner_email": user_email,
                    "google_email": google_email,
                    "credentials": credentials,
                },
                separators=(",", ":"),
            ).encode()
        ).decode()
        if account is None:
            account = GoogleWorkspaceAccountRecord(
                user_email=user_email,
                google_email=google_email,
                encrypted_credentials=encrypted,
                connected_at=now,
            )
            session.add(account)
        else:
            account.google_email = google_email
            account.encrypted_credentials = encrypted
            account.connected_at = now
    return_to = return_to if return_to.startswith("/") and not return_to.startswith("//") else "/settings"
    return f"{return_to}?google_workspace_connected=1"


async def disconnect_google_account(db_manager: Any, user_email: str) -> None:
    """Revoke the grant and delete account and pending OAuth state for this user."""
    try:
        _google_email, credentials = _get_credentials(db_manager, user_email)
    except WorkspaceNotConfigured:
        credentials = {}
    token = credentials.get("refresh_token") or credentials.get("token")
    if token:
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                await client.post(
                    "https://oauth2.googleapis.com/revoke", data={"token": token}
                )
        except httpx.HTTPError:
            logger.warning("Google token revocation request failed during disconnect.")
    with db_manager.session() as session:
        record = session.get(GoogleWorkspaceAccountRecord, user_email)
        if record is not None:
            session.delete(record)
        session.execute(
            delete(GoogleWorkspaceOAuthStateRecord).where(
                GoogleWorkspaceOAuthStateRecord.user_email == user_email
            )
        )


def workspace_tool_requires_approval(
    name: str, description: str = "", input_schema: dict[str, Any] | None = None
) -> bool:
    """Fail closed for unknown Workspace operations; gate reads of email bodies."""
    normalized = name.strip().lower()
    gmail_retrieval = normalized.startswith(("get_", "read_", "fetch_", "download_", "retrieve_", "gmail_get_", "gmail_read_"))
    if normalized.startswith("gmail") or "_gmail_" in normalized:
        gmail_retrieval = gmail_retrieval or bool(
            re.search(r"(?:^|_)(?:get|read|fetch|download|retrieve)(?:_|$)", normalized)
        )
        if gmail_retrieval and any(
            marker in normalized
            for marker in ("message", "thread", "attachment", "content", "body")
        ) and not normalized.startswith(("search_", "list_")):
            return True
        if _GMAIL_CONTENT_READ.search(normalized):
            return True
    if HITLGate.is_write_tool(normalized):
        return True
    if _READ_ACTION.search(normalized):
        # A read-named operation with mutation semantics in its schema is still gated.
        schema_text = json.dumps(input_schema or {}).lower()
        return any(
            marker in schema_text
            for marker in (
                "permission",
                "recipient",
                "requestbody",
                "inserttext",
                "deletecontent",
                "sendas",
            )
        )
    # Unknown verbs and operations default to approval rather than assuming a
    # newly-added Workspace endpoint is harmless.
    del description
    return True


def _credential_filename(email: str) -> str:
    return quote(email, safe="@._-") + ".json"


class GoogleWorkspaceMCPClient:
    """Short-lived, user-isolated stdio client for the upstream Workspace MCP."""

    _user_locks: ClassVar[dict[str, asyncio.Lock]] = {}

    def __init__(self, db_manager: Any, user_email: str, hitl_gate: HITLGate) -> None:
        self.db_manager = db_manager
        self.user_email = user_email
        self.hitl_gate = hitl_gate
        self._tools_cache: list[dict[str, Any]] | None = None

    async def _run(self, tool_name: str | None = None, arguments: dict[str, Any] | None = None):
        try:
            from mcp import ClientSession, StdioServerParameters
            from mcp.client.stdio import stdio_client
        except ImportError as exc:  # pragma: no cover - dependency is pinned
            raise WorkspaceNotConfigured("The MCP client dependency is unavailable.") from exc

        lock = self._user_locks.setdefault(self.user_email, asyncio.Lock())
        async with lock:
            google_email, credentials = _get_credentials(
                self.db_manager, self.user_email
            )
            with tempfile.TemporaryDirectory(prefix="workspace-mcp-") as temp_dir:
                credential_dir = Path(temp_dir) / "credentials"
                credential_dir.mkdir(mode=0o700)
                credential_path = credential_dir / _credential_filename(google_email)
                credential_path.write_text(json.dumps(credentials), encoding="utf-8")
                try:
                    credential_path.chmod(0o600)
                except OSError:  # Windows ACLs replace POSIX mode bits.
                    pass
                command = shlex.split(
                    os.getenv("GOOGLE_WORKSPACE_MCP_COMMAND", "uvx workspace-mcp"),
                    posix=os.name != "nt",
                )
                if not command:
                    raise WorkspaceNotConfigured("Workspace MCP command is empty.")
                inherited_names = (
                    "PATH",
                    "HOME",
                    "USERPROFILE",
                    "APPDATA",
                    "LOCALAPPDATA",
                    "TEMP",
                    "TMP",
                    "SYSTEMROOT",
                    "WINDIR",
                    "SSL_CERT_FILE",
                    "SSL_CERT_DIR",
                    "UV_CACHE_DIR",
                )
                env = {
                    name: os.environ[name]
                    for name in inherited_names
                    if os.environ.get(name)
                }
                env.update(
                    {
                        "WORKSPACE_MCP_CREDENTIALS_DIR": str(credential_dir),
                        "GOOGLE_OAUTH_CLIENT_ID": credentials["client_id"],
                        "GOOGLE_OAUTH_CLIENT_SECRET": credentials["client_secret"],
                        "USER_GOOGLE_EMAIL": google_email,
                    }
                )
                for name in ("GOOGLE_PSE_API_KEY", "GOOGLE_PSE_ENGINE_ID"):
                    if os.getenv(name):
                        env[name] = os.environ[name]
                server_params = StdioServerParameters(
                    command=command[0],
                    args=[*command[1:], "--single-user"],
                    env=env,
                )
                try:
                    async with (
                        stdio_client(server_params) as (read_stream, write_stream),
                        ClientSession(read_stream, write_stream) as session,
                    ):
                            await session.initialize()
                            if tool_name is None:
                                result = await session.list_tools()
                                return [
                                    {
                                        "name": tool.name,
                                        "description": tool.description or "",
                                        "input_schema": tool.inputSchema or {},
                                    }
                                    for tool in result.tools
                                ]
                            result = await session.call_tool(tool_name, arguments or {})
                            if getattr(result, "isError", False):
                                error_text = " ".join(
                                    str(getattr(item, "text", ""))
                                    for item in result.content
                                )[:500]
                                if _reauthentication_required(error_text):
                                    raise WorkspaceNotConfigured(
                                        "Google authorization has expired, was revoked, "
                                        "or needs additional scopes. [Reconnect from Settings](/settings)."
                                    )
                                raise RuntimeError(
                                    "Workspace MCP tool returned an error: "
                                    + error_text
                                )
                            return "\n".join(
                                str(getattr(item, "text", ""))
                                for item in result.content
                                if getattr(item, "text", None)
                            )
                except Exception as exc:
                    if _reauthentication_required(str(exc)):
                        raise WorkspaceNotConfigured(
                            "Google authorization has expired, was revoked, or needs "
                            "additional scopes. [Reconnect from Settings](/settings)."
                        ) from exc
                    raise
                finally:
                    # google_workspace_mcp writes refreshed credentials to the
                    # same email-keyed file. Save refresh rotations before cleanup.
                    try:
                        updated = json.loads(credential_path.read_text(encoding="utf-8"))
                        _save_credentials(self.db_manager, self.user_email, google_email, updated)
                    except (OSError, json.JSONDecodeError, WorkspaceNotConfigured):
                        logger.warning("Could not persist refreshed Workspace credentials.")

    async def list_tools(self) -> list[dict[str, Any]]:
        """Discover all tools exposed by the upstream server without filtering."""
        if self._tools_cache is None:
            self._tools_cache = await self._run()
        return list(self._tools_cache)

    async def call_tool(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        *,
        approval_id: str | None,
        chat_id: str,
    ) -> str:
        """Apply the HITL policy, then execute exactly the discovered tool call."""
        tools = await self.list_tools()
        tool = next((item for item in tools if item["name"] == tool_name), None)
        if tool is None:
            raise ValueError(f"Unknown Google Workspace tool: {tool_name}")
        if workspace_tool_requires_approval(
            tool_name, tool["description"], tool["input_schema"]
        ):
            await self.hitl_gate.require_approval(
                tool_name,
                arguments,
                user=self.user_email,
                chat_id=chat_id,
                approval_id=approval_id,
                explicit_user_approval=True,
            )
        return await self._run(tool_name, arguments)


def workspace_catalog(tools: list[dict[str, Any]]) -> str:
    """Format every discovered tool; descriptions/schemas remain reference data."""
    entries = []
    for tool in tools:
        schema = json.dumps(tool.get("input_schema") or {}, ensure_ascii=False)
        entries.append(
            f"- {tool['name']}: {tool.get('description', '')[:350]}\n"
            f"  input schema: {schema[:2400]}"
        )
    return "\n".join(entries)
