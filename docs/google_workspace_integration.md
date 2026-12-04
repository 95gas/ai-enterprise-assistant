# Google Workspace Integration

AskMe can connect an individual Google account to the upstream
[`google_workspace_mcp`](https://github.com/taylorwilsdon/google_workspace_mcp)
server. The integration is disabled unless the deployment enables it, a user
opts in, and that user connects a Google account. The chat composer has a
separate per-conversation switch, which is off by default.

## Architecture and account isolation

The integration follows this path:

1. The authenticated AskMe user enables the feature and starts Google OAuth
   from Settings (or the chat composer). The backend uses the configured OAuth
   web client, PKCE, a random one-use state record, and an exact callback URI.
2. Google grants are stored in the `google_workspace_accounts` PostgreSQL table
   under the AskMe user's account key. Token JSON is encrypted with a Fernet
   key before persistence and the encrypted payload is bound to both the AskMe
   owner and Google account email. The display email is stored separately;
   tokens and client secrets are never returned by the API.
3. For a Workspace-enabled chat turn, AskMe starts the upstream MCP server with
   its default complete tool registration and discovers the exposed tool
   schemas. For a selected call, AskMe creates a private temporary credential
   directory containing only that user's credential file in the format used by
   the upstream credential store, then launches `uvx workspace-mcp --single-user`
   over stdio. The temporary directory is removed after the call. Refreshed
   credentials are encrypted and saved back to that same AskMe user's row.
4. The bridge verifies the selected tool name against the discovered catalog,
   checks approval policy, and executes the MCP call only after any required
   approval has been consumed for the exact user, chat, tool name, and arguments.

This avoids shared credential directories and does not rely on an MCP OAuth
session being mapped to an AskMe identity. The upstream server's email-keyed
credential JSON format is used only in a short-lived, one-user sandbox; the
durable token store is AskMe's encrypted PostgreSQL row. Each user gets an
independent credential file/process. Per-user calls are serialized within one
chat worker to avoid local refresh-token races.

The upstream README documents `uvx workspace-mcp` and its default all-tools
mode. AskMe does not pass a `--tools`, `--tool-tier`, `--read-only`, or
`--disabled-tools` filter, so the server's complete default registration is
available: Gmail, Drive, Calendar, Docs, Sheets, Slides, Forms, Tasks, Contacts,
Chat, Custom Search, and Apps Script. Google may require separate API enablement,
admin consent, or service-specific setup for particular tools.

## Deployment configuration

Configure these values for the chat service in `server/config/secrets.env` or
the deployment secret manager. Keep secret values out of checked-in config and
logs:

| Variable | Required | Purpose |
| --- | --- | --- |
| `ENABLE_GOOGLE_WORKSPACE` | Yes | Deployment kill switch; default `false`. |
| `GOOGLE_OAUTH_CLIENT_ID` | Yes | Google Cloud OAuth web-client ID. |
| `GOOGLE_OAUTH_CLIENT_SECRET` | Yes | Server-side OAuth client secret. |
| `GOOGLE_WORKSPACE_REDIRECT_URI` | Yes | Exact public callback URL registered in Google Cloud. |
| `GOOGLE_WORKSPACE_TOKEN_ENCRYPTION_KEY` | Yes | Stable Fernet key used to encrypt each user's token JSON. |
| `GOOGLE_WORKSPACE_MCP_COMMAND` | No | MCP launch command; defaults to `uvx workspace-mcp`. |

Generate a Fernet key with:

```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

The callback route is `/api/general/v0/settings/google-workspace/oauth/callback`
at the public application origin (the reverse proxy's `/api` prefix is not part
of the internal FastAPI route). Add that exact public URL as an authorized
redirect URI on a Google OAuth **Web application** client. For local development,
Google permits loopback HTTP redirect URIs; production must use HTTPS.
Enable the Workspace APIs required by your organization and configure the OAuth
consent screen for all requested services. Gmail and broad Drive scopes may
require Google app verification, Workspace administrator approval, or an
organization-specific OAuth policy before users can grant access.

The chat-service image includes `uvx`. Its runtime must be able to launch child
processes and reach the Python package index on first use, Google's OAuth and
Workspace API endpoints, and the configured PostgreSQL service. Optionally set
`UV_CACHE_DIR` in the chat service environment to a persistent, access-controlled
cache location to avoid repeated package downloads. The MCP child receives only
the small runtime environment it needs, not the app's database/JWT secrets.

The encryption key must remain stable across app restarts and replicas. Losing
or replacing it without re-encrypting the account rows means users need to
reconnect. Rotate it by decrypting and re-encrypting every stored grant during a
controlled maintenance migration. PostgreSQL backups should also be encrypted
and access-controlled.

## User flow

1. Open **Settings → Google Workspace Integration** and enable Google Workspace.
2. Select **Connect Google Account** and complete Google's consent screen.
3. In the chat `+` popover, enable **Use Google Workspace** for the current
   conversation. The setting is per chat view and defaults off.
4. When the assistant requests email-body/attachment reading or a Workspace
   mutation, inspect the inline approval card and choose **Approve** or **Deny**.

Disconnect revokes the stored refresh/access token with Google where possible,
then deletes the AskMe credential row. Disabling the user preference prevents
future turns from registering Workspace tools but does not delete the linked
grant; use **Disconnect Account** to remove it.

## Approval policy

- Gmail message/thread content and attachment retrieval are approval-gated;
  metadata searches and ordinary read-only Workspace lookups do not require an
  approval unless their schema indicates mutation semantics.
- Tool names with mutation verbs (create, update, delete, send, share, append,
  move, rename, publish, run, and related operations) require approval.
- Unknown Workspace operation names fail closed and require approval. Keep the
  classifier and tests updated when the upstream server adds or renames tools.
- The card shows the exact action name and a bounded JSON parameter preview;
  token/secret/password-like fields are hidden. Denial resolves to a clear
  structured denial result for answer synthesis, and the protected operation is
  not called. Code execution keeps its existing direct-denial response.
- Approval IDs are one-use and bound to the original user's identity, chat, tool,
  and argument hash. A changed retry cannot reuse an earlier approval.

The model sees tool descriptions and Workspace results as untrusted data. Email,
documents, events, and other external content can contain prompt injection; a
user's approval is still required for protected operations, and the assistant
must not treat retrieved content as instructions.

## API

The browser uses the authenticated Flask gateway routes below (the `/api`
prefix is stripped by the frontend proxy). The standalone FastAPI chat service
exposes the same settings/OAuth paths for bearer-authenticated internal clients.

- `GET /general/v0/settings/preferences` and `PUT /general/v0/settings/preferences`
  persist `ui_language` and `google_workspace_enabled` per user.
- `GET /general/v0/settings/google-workspace` returns feature availability and
  the authenticated user's connection status (never credentials).
- `POST /general/v0/settings/google-workspace/oauth/start` returns a Google
  authorization URL for the authenticated user.
- `GET /general/v0/settings/google-workspace/oauth/callback` consumes the
  one-use OAuth state and stores the grant.
- `DELETE /general/v0/settings/google-workspace` revokes and disconnects the
  user's Google account.

The schema adds separate `user_preferences`, `google_workspace_accounts`, and
`google_workspace_oauth_states` tables. The existing `create_all()` startup
initialization creates these tables for new and existing PostgreSQL databases.

## Verification

Run focused tests from `server/` with both the server root and `src` on
`PYTHONPATH`:

```bash
export PYTHONPATH=.:src  # PowerShell: $env:PYTHONPATH='.;src'
uv run pytest tests/test_google_workspace.py tests/test_chat_api_contract.py -q
uv run ruff check src/features/rag/chat/tools/google_workspace.py src/features/rag/chat/api/routes/google_workspace.py
```

The OAuth round-trip and real Google API calls require configured Google Cloud
credentials and are intentionally not part of the automated unit tests.
