# Local filesystem agent

Small per-user Docker agent that mounts one dedicated host folder and opens an
authenticated outbound WebSocket to the remote chat service. It performs the
host filesystem operations requested by Harness `FileSystem`; it does not
provide shell or code-execution capabilities.

## Setup

Copy `.env.example` to `.env`, configure the backend WebSocket URL, account
email, that user's unique agent token, and matching host root/prefix. Register
the email-to-token pair in the remote chat service's `FILESYSTEM_AGENT_TOKENS`.

From the repository root:

```powershell
docker compose --file docker/docker-compose.local-filesystem-agent.yml --env-file services/local-filesystem-agent/.env up -d --build
```

Only the configured host folder is mounted. User grants must be descendants of
that mount. Writes require explicit chat approval and the agent checks the
mount/grant boundary again before applying them.

See [the full filesystem guide](../../docs/local_filesystem.md) for deployment,
permissions, and troubleshooting details.

## Test

```powershell
uv sync --locked --group dev
uv run python -m pytest tests
```
