# Gateway service

The gateway is the compatibility Flask/Socket.IO application that still serves
legacy chat, upload, and real-time routes. Its source and isolated Python project
live here; shared domain and infrastructure code lives in `packages/common`.

## Layout

- `app.py`, `wsgi.py`: Flask application and WSGI entry point.
- `api/`: login, conversation, and document-ingestion blueprints.
- `pyproject.toml`, `uv.lock`: gateway dependency environment.

The Compose service is still named `server` to preserve existing network and
deployment references. Its image is assembled by `docker/services/Dockerfile`
with the service and shared source placed at the compatibility import paths
expected by the legacy application.

## Run

Configure `config/secrets.env`, then start the gateway and dependencies from the
repository root:

```powershell
docker compose --file docker/docker-compose.yml --env-file config/secrets.env up -d --build server
```

The gateway listens on port `8080` by default. Its schema bootstrap script is
`docker/server/DB_initialization.py`; Compose runs it before starting the Flask
app. For all supported routes, see [the API guide](../../docs/api_and_realtime_spec.md).

## Migration note

New APIs belong in their owning FastAPI service. Keep this gateway only for
compatibility routes until those callers have been migrated.
