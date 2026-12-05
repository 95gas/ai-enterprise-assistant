# Local filesystem access (Pydantic AI Harness)

AskMe uses the Pydantic AI Harness `FileSystem` capability for local-file tools.
The Harness capability runs in a small isolated Python service so it does not
change the main server's model or document-processing dependencies. A local
companion on the user's computer provides the filesystem workspace; the backend
does not try to resolve Windows paths inside its Linux container. The isolated
service receives only the companion URL and token, not the model-provider keys.

## Install and start the companion

Install Node.js 20 or newer on the Windows computer. Generate a random token
from PowerShell:

```powershell
node -p "require('crypto').randomBytes(32).toString('hex')"
```

Set the value as `FILESYSTEM_COMPANION_TOKEN` in
`server/config/secrets.env`. Use the same value to start the companion:

```powershell
cd local-filesystem-agent
npm install
.\start.ps1
```

After changing the token or companion URL, restart the backend services. Keep
the companion running while using local files. It listens on port `8765` and
binds to the host so Docker can reach it through `host.docker.internal`. For a
deployed frontend, add its exact origin to `FILESYSTEM_ALLOWED_ORIGINS`. Do not
expose the companion port to the public internet.

Docker Compose starts the isolated `filesystem-harness` service and configures
the companion URL as `http://host.docker.internal:8765`. For services running
directly on the same computer, set `FILESYSTEM_COMPANION_URL` to
`http://127.0.0.1:8765` and `FILESYSTEM_HARNESS_URL` to the running Harness
service (usually `http://127.0.0.1:8766`). The Harness service is internal to
the Compose network and its port is not published to the host.

To run the Harness service directly during development, open a second terminal:

```powershell
cd filesystem-harness
uv sync
$env:FILESYSTEM_COMPANION_URL = "http://127.0.0.1:8765"
$env:FILESYSTEM_COMPANION_TOKEN = "<the same token used by the backend and companion>"
uv run uvicorn main:app --host 127.0.0.1 --port 8766
```

## Choose paths in Settings

Open **Settings → Allowed Local Folders & Files**, then use **Choose folder…**
or **Choose file…** to open the native Windows picker. The selected absolute
Windows path is shown in the list. You may also enter an existing path manually.
Click **Save** to validate and persist the list. The companion performs the
existence/canonical-path check on Windows. Remove a row and save to revoke its
grant. Filesystem roots are rejected.

At runtime, the Harness service exposes each saved grant under a virtual path
such as `grant-0/` or `grant-1/report.txt`. These virtual paths keep host-specific
paths out of the workspace API; the specialist is shown the mapping so it can
use the right workspace path. Folder grants include descendants. A file grant
exposes only that file, not its siblings or parent contents.

## Agent tools and approval policy

The filesystem specialist uses the Harness `FileSystem` toolset to list and
inspect directories, search and read files, and make requested changes. Its
tools include `read_file`, `write_file`, `edit_file`, `list_directory`,
`search_files`, `find_files`, `create_directory`, and `file_info`. No shell or
general-purpose command tool is provided.

Reads and searches run without an approval prompt. `write_file`, `edit_file`,
and `create_directory` require explicit chat approval; the operation is sent to
the Harness service and companion only after the existing HITL gate accepts the
matching approval. The companion independently validates every workspace path,
including symlink targets, against the saved grants. Denying leaves the local
filesystem unchanged. The Harness toolset also protects `.git`, `.env`, key, and
secret paths from writes by default.

## Troubleshooting

- **Path picker unavailable:** confirm the companion is running, the token
  matches in the backend and companion, and the website origin is listed in
  `FILESYSTEM_ALLOWED_ORIGINS`.
- **Filesystem specialist unavailable:** confirm the `filesystem-harness`
  service is running and the backend has `FILESYSTEM_HARNESS_URL` configured.
- **Cannot reach Windows files:** in Docker Desktop, confirm the backend and
  Harness service can reach the Windows host on port `8765`; use
  `http://host.docker.internal:8765` as the companion URL.
- **Grant no longer works:** save the allowed path again. The companion checks
  that it still exists and canonicalizes it on the Windows computer.
