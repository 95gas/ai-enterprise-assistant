"""Authenticated Socket.IO endpoint for service-published realtime events."""

import os
from http.cookies import SimpleCookie
from urllib.parse import quote

import httpx
import socketio


def _redis_url() -> str:
    """Build the shared Redis URL used by Socket.IO publishers and subscribers."""
    explicit_url = os.getenv("REDIS_URL")
    if explicit_url:
        return explicit_url

    password = os.getenv("REDIS_PASSWORD", "")
    auth = f":{quote(password, safe='')}@" if password else ""
    host = os.getenv("REDIS_HOST", "localhost")
    port = os.getenv("REDIS_PORT", "6379")
    database = os.getenv("REDIS_DB", "0")
    return f"redis://{auth}{host}:{port}/{database}"


def _access_token(environ: dict, auth: dict | None) -> str | None:
    """Read the HttpOnly access cookie or an explicit Socket.IO auth token."""
    if isinstance(auth, dict) and isinstance(auth.get("token"), str):
        return auth["token"]

    cookie = SimpleCookie()
    cookie.load(environ.get("HTTP_COOKIE", ""))
    morsel = cookie.get(os.getenv("AUTH_COOKIE_NAME", "access_token"))
    return morsel.value if morsel else None


manager = socketio.AsyncRedisManager(_redis_url(), channel="flask-socketio")
allowed_origins = [
    origin.strip()
    for origin in os.getenv(
        "SOCKETIO_ALLOWED_ORIGINS",
        os.getenv("ALLOWED_ORIGINS_LIST", "http://localhost:5173"),
    ).split(",")
    if origin.strip()
]
sio = socketio.AsyncServer(
    async_mode="asgi",
    client_manager=manager,
    cors_allowed_origins=allowed_origins,
    logger=False,
    engineio_logger=False,
)


@sio.event
async def connect(sid: str, environ: dict, auth: dict | None = None) -> bool:
    """Accept only clients presenting a valid auth-service access token."""
    token = _access_token(environ, auth)
    if not token:
        return False

    auth_service_url = os.getenv("AUTH_SERVICE_URL", "http://localhost:8003").rstrip(
        "/"
    )
    try:
        async with httpx.AsyncClient(timeout=5) as client:
            response = await client.get(
                f"{auth_service_url}/verify",
                headers={"Authorization": f"Bearer {token}"},
            )
        if response.status_code != 200:
            return False
        email = response.json()["user"]["email"]
        if not isinstance(email, str) or not email:
            return False
    except (httpx.HTTPError, KeyError, TypeError, ValueError):
        return False

    await sio.save_session(sid, {"email": email})
    return True


async def health_app(scope, receive, send):
    """Serve a small health response for container probes."""
    if scope["type"] != "http":
        return
    status = 200
    body = b'{"healthcheck":"REALTIME SERVICE OK"}'
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [(b"content-type", b"application/json")],
        }
    )
    await send({"type": "http.response.body", "body": body})


app = socketio.ASGIApp(sio, other_asgi_app=health_app, socketio_path="socket.io")
