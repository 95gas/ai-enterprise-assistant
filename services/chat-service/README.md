# Chat service

FastAPI chat API and multi-agent orchestration service. It owns chat endpoints,
specialist routing, synthesis, guardrails, approval handling, Google Workspace
integration, and Harness `FileSystem` tools.

## Layout and configuration

- `app.py`: FastAPI entry point, HTTP routes, and authenticated
  `/filesystem/agent` WebSocket endpoint.
- `src/agents/`, `src/core/`, `src/api/`, `src/tools/`: chat implementation.
- `config/chat.yaml`: chat prompts, guardrails, routing, and attachment limits.
- `pyproject.toml`, `uv.lock`: isolated Pydantic AI/Harness environment.

Shared settings and model defaults are under root `config/`; local filesystem
agent setup is in [the filesystem guide](../../docs/local_filesystem.md).

## Run and test

Start it with its dependencies using Compose from the repository root:

```powershell
docker compose --file docker/docker-compose.yml --env-file config/secrets.env up -d --build chat-service
```

The host port is `8001` by default. For the service tests:

```powershell
uv sync --locked --group dev
uv run python -m pytest tests
```

The Docker builder assembles the service source into the legacy `src.features.*`
compatibility layout expected by the current app entry point. Keep changes to
this service's lockfile separate from `md-maker`'s Marker-compatible project.
