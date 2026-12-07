# Local filesystem access

The **chat-service** uses Pydantic AI Harness `FileSystem` as its only filesystem
toolset—no `Coder`, shell, or separate Harness service. When the backend is
remote, a small Docker agent runs on the user's computer, mounts one configured
folder, and opens an authenticated outbound WebSocket to chat-service. The
Harness `FileSystem` tools remain in chat-service; the local container provides
the workspace operations against the mounted files.

Filesystem tool access is controlled separately from the local agent identity:
the authenticated user must have the `filesystem-access-enabled` policy group
(or `admin`) before chat-service will load filesystem tools. The group can be
assigned with `scripts/create_user.py` or `credentials.groups` in
`config/users.yaml`; see [Permissions and groups](permissions_and_groups.md).
After access is granted, the user still needs an agent configured for their
account and saved path grants in Settings. A group alone does not connect an
agent or grant access to any files.

Each service has its own Python project and lockfile. The Harness dependency is
in `services/chat-service/pyproject.toml`; Marker stays in the separate
`services/md-maker` environment.

## Configure the remote backend

Generate a unique high-entropy token for each user agent. In the remote
deployment's `config/secrets.env`, set `FILESYSTEM_AGENT_TOKENS` to a JSON
object mapping each user's email to their token, for example:

```dotenv
FILESYSTEM_AGENT_TOKENS='{"alice@example.com":"alice-unique-token"}'
```

Set the corresponding user's token in that agent's local `.env`. The server
binds each token to its email, so an agent cannot claim another user's identity.
Protect these values as secrets; do not expose them to browser JavaScript.

The remote chat-service must be reachable over HTTPS/WSS, with the
`/filesystem/agent` WebSocket route forwarded to chat-service. The agent connects
outbound, so it does not need a public inbound port.

## Run the local Docker agent

Copy `services/local-filesystem-agent/.env.example` to
`services/local-filesystem-agent/.env` and configure:

- `FILESYSTEM_AGENT_BACKEND_URL`: the base WSS origin of the remote chat service
  (the agent appends `/filesystem/agent`).
- `FILESYSTEM_AGENT_ID`: the user's account email, matching the account used in
  AskMe.
- `FILESYSTEM_AGENT_TOKEN`: this user's unique secret, mapped to their
  `FILESYSTEM_AGENT_ID` in the remote backend's `FILESYSTEM_AGENT_TOKENS` JSON.
- `FILESYSTEM_HOST_ROOT`: the host folder to mount. It defaults to the current
  user's home directory (`USERPROFILE` on Windows, such as `C:/Users/alice`).
  Override it with a narrower folder such as `C:/Users/alice/Documents` if desired.
- `FILESYSTEM_HOST_PREFIX`: the host path used to map saved absolute host paths
  into `/workspace-data`. It defaults to `FILESYSTEM_HOST_ROOT`.
- `FILESYSTEM_ALLOWED_ORIGINS`: the frontend origin allowed to check local-agent
  health.

Start it from the repository root:

```powershell
docker compose -f docker/docker-compose.local-filesystem-agent.yml `
  --env-file services/local-filesystem-agent/.env up --build
```

By default, the container mounts the current user's home folder; it mounts only
the configured `FILESYSTEM_HOST_ROOT`. It exposes its health endpoint on
`127.0.0.1:8765`, runs with a read-only container filesystem, and connects
outbound to the backend. Choose the narrowest root that includes the folders
the user wants to grant. User grants must be files or folders beneath that root;
folders include descendants, while file grants include only that exact file.

## Grant files in Settings

Open **Settings → Allowed Local Folders & Files**, choose **Select folder or
file**, browse the mounted root, and select the folder or file to grant. The
picker lists names through the local agent; selecting a path adds it to the
allowlist but does not save it until you press **Save**. The agent checks that
each grant exists and resolves within the mount before chat-service exposes
filesystem tools. Settings indicates whether the local agent is detected; the
backend only exposes tools when an agent authenticated for the signed-in user is
connected.

In the model's workspace, grants appear under virtual paths such as `grant-0/`
or `grant-1/report.txt`, not as host paths. Revoking a grant means removing it
from Settings and saving.

## Tools and approval policy

The specialist receives Harness FileSystem tools for reading, listing,
searching, finding files, and inspecting metadata. `write_file`, `edit_file`,
and `create_directory` require explicit chat approval before chat-service
dispatches the operation to the local agent. The local agent independently
checks the mount boundary and the saved grant on every operation. The Harness
toolset protects `.git`, `.env`, key, and secret paths from writes by default.

## Troubleshooting

- **Agent not connected:** check `FILESYSTEM_AGENT_BACKEND_URL`, the shared
  token mapping, the user email in `FILESYSTEM_AGENT_ID`, and the remote WebSocket
  ingress rule for `/filesystem/agent`. Also confirm the user has the
  `filesystem-access-enabled` group and has saved at least one allowed path.
- **Grant rejected:** confirm it exists beneath `FILESYSTEM_HOST_PREFIX` and
  that the corresponding host folder is mounted at `/workspace-data`.
- **No local health status:** check that the local Compose agent is running and
  that the frontend origin appears in `FILESYSTEM_ALLOWED_ORIGINS`.
