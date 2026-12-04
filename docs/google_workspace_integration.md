# Google Workspace Integration

AskMe can connect an individual Google account to the upstream
[`google_workspace_mcp`](https://github.com/taylorwilsdon/google_workspace_mcp)
server. The integration is disabled unless the deployment enables it, a user
opts in, and that user connects a Google account. The chat composer has a
separate per-conversation switch, which is off by default.

## Architecture and account isolation

**This is a multi-user connection, not one shared Workspace account.** The
Google OAuth client ID/secret identify the AskMe application and are shared
deployment configuration. Each AskMe user separately chooses **Connect Google
Account** and signs in to their own Google account. AskMe stores that user's
encrypted grant under their AskMe account key, and every MCP invocation receives
only that user's grant. One user's connected Google account is not used as a
fallback for another user.

| Shared once per AskMe deployment | Separate for each AskMe user | 
| ----- | ----- | 
| Google OAuth client ID/secret, callback URL, encryption key, and MCP command | AskMe login, Workspace opt-in, connected Google email, encrypted OAuth grant, and disconnect action | 
| Admin enables the integration and configures Google consent/API access | User consents to their own Google account; the account can differ from the AskMe login email | 
| The same upstream MCP package and tool catalog | Per-chat Workspace switch and per-action approval/denial | 

So after the administrator completes deployment setup, **any eligible AskMe user**
can connect their personal Google account independently. The deployment does not
need a separate OAuth client per user, and users do not share tokens or Google
data with one another through this integration.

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

Follow these steps in order to set up the Google Cloud project, enable the
required APIs, create the OAuth client, and configure AskMe's environment.

### 1. Create or select the Google Cloud project

1. Open the [Google Cloud Console](https://console.cloud.google.com/).
2. Select an existing project or create a new project that will own AskMe's
   OAuth application and enabled Workspace APIs.
3. Note the **Project ID**—you will use it in the `gcloud` commands below.

### 2. Enable Workspace APIs with `gcloud`

Install the [Google Cloud CLI](https://cloud.google.com/sdk/docs/install), sign
in, and confirm the account and project you intend to change:

```powershell
gcloud auth login
gcloud init
```

Set your Google Cloud project ID in your shell session (PowerShell example):

```powershell
$PROJECT_ID = "your-gcp-project-id"
```

Enable the standard Workspace APIs along with their corresponding Google
Workspace MCP service endpoints (`*mcp.googleapis.com`, which are required when
connecting via Google's MCP-enabled service layer or restricted enterprise
environments):

```powershell
gcloud services enable gmail.googleapis.com gmailmcp.googleapis.com drive.googleapis.com drivemcp.googleapis.com calendar-json.googleapis.com calendarmcp.googleapis.com docs.googleapis.com docsmcp.googleapis.com sheets.googleapis.com sheetsmcp.googleapis.com slides.googleapis.com slidesmcp.googleapis.com forms.googleapis.com tasks.googleapis.com tasksmcp.googleapis.com people.googleapis.com chat.googleapis.com chatmcp.googleapis.com script.googleapis.com --project=$PROJECT_ID
```

Verify enabled services:

```powershell
gcloud services list --enabled --project=$PROJECT_ID
```

API enablement is project-wide; it does not connect users' accounts or let users
access one another's data.

The upstream MCP server also exposes Google Custom Search, but its API is closed
to new customers and scheduled for discontinuation on **January 1, 2027**. Only
try enabling it for an existing eligible project:

```powershell
gcloud services enable customsearch.googleapis.com --project=$PROJECT_ID
```

It also requires a Programmable Search Engine and API key. If you use it, put
`GOOGLE_PSE_API_KEY` and `GOOGLE_PSE_ENGINE_ID` in the backend secret
environment. These deployment-level values are separate from users' OAuth
grants; restrict the API key to Custom Search and appropriate server origins/IPs
where possible. See Google's
[Custom Search JSON API notice](https://developers.google.com/custom-search/v1/overview).

Some APIs need additional setup beyond `gcloud services enable`:

* **Apps Script:** each Google user may need to enable the API in their own
  [Apps Script settings](https://script.google.com/home/usersettings). This is
  a per-user setting and may affect that user's other apps.

* **Google Chat:** configure the Chat app in the Cloud Console and Workspace
  organization as described in Google's
  [Chat API setup](https://developers.google.com/workspace/chat/quickstart).

* Workspace administrators may need to approve the OAuth application or its
  scopes for their organization.

### 3. Configure OAuth consent and create the Web application client

In the [Google Cloud Console](https://console.cloud.google.com/) (with your
`$PROJECT_ID` selected):

1. Open **Google Auth Platform → Audience** and configure the consent screen.
   Choose **Internal** only when every user is in your Google Workspace
   organization. Choose **External** if people will connect consumer/personal
   Google accounts or accounts outside your organization. Add test users while
   the app is in Testing. External apps left in Testing receive refresh tokens
   that expire after seven days; production use generally requires publishing
   the consent screen and completing any verification Google requires.

2. In **Google Auth Platform → Data Access**, configure the Workspace scopes
   needed for the enabled services. This integration requests broad read/write
   scopes so all upstream tools can be available. Gmail and broad Drive scopes
   are sensitive or restricted and can require verification and administrator
   approval.

3. Open **Google Auth Platform → Clients → Create client**. Choose **Web
   application**, give it a recognizable name such as `AskMe Workspace`, and
   add the exact `GOOGLE_WORKSPACE_REDIRECT_URI` as an **Authorized redirect
   URI**. For the default local Compose setup, this is
   `http://localhost:5173/api/general/v0/settings/google-workspace/oauth/callback`.
   For production, use the public HTTPS app origin and the same callback path.
   The browser-based JavaScript-origin field is not used by this server-side
   authorization-code flow.

4. Create the client and copy its **Client ID** and **Client secret** for the
   environment configuration step below. The client secret belongs only on the
   server; do not put it in Vite/client variables or commit it to Git.

The callback URI must match exactly, including scheme, hostname, port, path, and
the `/api` prefix seen by the browser. If you open AskMe via `127.0.0.1`, a
custom port, or a production hostname, register that exact URL instead of the
`localhost` example.

### 4. Configure AskMe environment variables and restart services

Configure these values for the chat service in `server/config/secrets.env` or
the deployment secret manager. Keep secret values out of checked-in config and
logs:

| Variable | Required | Purpose | 
| ----- | ----- | ----- | 
| `ENABLE_GOOGLE_WORKSPACE` | Yes | Deployment kill switch; default `false`. | 
| `GOOGLE_OAUTH_CLIENT_ID` | Yes | Google Cloud OAuth web-client ID. | 
| `GOOGLE_OAUTH_CLIENT_SECRET` | Yes | Server-side OAuth client secret. | 
| `GOOGLE_WORKSPACE_REDIRECT_URI` | Yes | Exact public callback URL registered in Google Cloud. | 
| `GOOGLE_WORKSPACE_TOKEN_ENCRYPTION_KEY` | Yes | Stable Fernet key used to encrypt each user's token JSON. | 
| `GOOGLE_WORKSPACE_MCP_COMMAND` | No | MCP launch command; defaults to `uvx workspace-mcp`. | 
| `GOOGLE_PSE_API_KEY` | No | Deployment-level Custom Search API key, only for eligible projects that use the optional Custom Search tool. | 
| `GOOGLE_PSE_ENGINE_ID` | No | Programmable Search Engine ID paired with `GOOGLE_PSE_API_KEY`. | 

Generate a Fernet key with:

```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

#### Local Docker Compose example

For the default local Compose UI at `http://localhost:5173`, the relevant
entries in the **private, git-ignored** `server/config/secrets.env` look like
this (replace the two Google values and generated key; do not include the angle
brackets):

```dotenv
ENABLE_GOOGLE_WORKSPACE=true
GOOGLE_OAUTH_CLIENT_ID=123456789-example.apps.googleusercontent.com
GOOGLE_OAUTH_CLIENT_SECRET=your-google-web-client-secret
GOOGLE_WORKSPACE_REDIRECT_URI=http://localhost:5173/api/general/v0/settings/google-workspace/oauth/callback
GOOGLE_WORKSPACE_TOKEN_ENCRYPTION_KEY=paste-the-generated-Fernet-key-here
# Optional; this is already the default.
GOOGLE_WORKSPACE_MCP_COMMAND=uvx workspace-mcp
# Optional: only for an existing project eligible to use Custom Search.
GOOGLE_PSE_API_KEY=your-restricted-custom-search-api-key
GOOGLE_PSE_ENGINE_ID=your-programmable-search-engine-id
```

Generate the encryption key from PowerShell in the `server` directory:

```powershell
uv run python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

After saving the environment file, recreate the backend services so they read
the new values. From the repository's `docker/` directory, for example:

```powershell
docker compose --env-file ../server/config/secrets.env up -d --force-recreate server chat-service
```

Then open **Settings → Google Workspace Integration**, enable it, and connect a
Google account. In the chat `+` popover, switch **Use Google Workspace** on for
the conversation. The deployment flag, user's Settings opt-in, account
connection, and per-chat switch are all required; leaving any one off keeps the
MCP tools out of that chat turn.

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

## OAuth Scopes and Granted Permissions

When configuring **Google Auth Platform → Data Access** or reviewing user
consent prompts, the baseline read/write integration relies on the following
OAuth 2.0 scopes. Each scope defines the exact actions AskMe can perform on a
connected user's behalf (subject to the inline approval policy below).

| Service | API Name | Scope (`Ambito`) | Access Level | 
| ----- | ----- | ----- | ----- | 
| **User Info** | Google OAuth2 | `.../auth/userinfo.email` | Read-only (Identity) | 
| **Email** | Gmail API | `.../auth/gmail.modify` | Read & Write (No permanent delete/settings) | 
| **Drive** | Google Drive API | `.../auth/drive.file` *(or `.../auth/drive`)* | Read & Write | 
| **Docs** | Google Docs API | `.../auth/documents` | Read & Write | 
| **Calendar** | Google Calendar API | `.../auth/calendar.events` | Read & Write (Events only) | 

### Detailed Breakdown of Grants & Allowed Actions

* **User Account Identity (`https://www.googleapis.com/auth/userinfo.email`)**
  * **Allowed actions:** Identify the primary email address of the authenticated user and bind the stored token grant to their AskMe account.
  * **Restricted actions:** Cannot view private profile details (unless `userinfo.profile` is added) or modify Google account settings.

* **Gmail (`https://www.googleapis.com/auth/gmail.modify`)**
  * **Allowed actions:** Read email messages, threads, attachments, and labels; create, update, and delete drafts; apply or remove labels; mark messages read/unread; move messages to Trash; and compose/send emails on the user's behalf.
  * **Restricted actions:** Cannot permanently bypass Trash to wipe emails immediately (which requires full `mail.google.com`) and cannot create, modify, or delete Gmail filters or forwarding rules.

* **Google Drive (`https://www.googleapis.com/auth/drive.file` or `https://www.googleapis.com/auth/drive`)**
  * **Allowed actions (`drive.file` — recommended least-privilege):** Create new files and folders, and read, download, update, organize, or delete **only** files created by AskMe or explicitly opened/shared with the app by the user. Cannot access pre-existing unrelated files.
  * **Allowed actions (`drive` — full Drive access):** Full read, search, download, upload, edit, share, and delete access across **every** file and folder in the user's Drive.

* **Google Docs (`https://www.googleapis.com/auth/documents`)**
  * **Allowed actions:** Inspect structural content, text, formatting, tables, and headers/footers of Google Docs; create new documents; and insert, replace, format, or delete text and document elements.
  * **Restricted actions:** Does not grant access to Google Sheets or Google Slides unless their corresponding scopes are separately configured.

* **Google Calendar (`https://www.googleapis.com/auth/calendar.events`)**
  * **Allowed actions:** Read event details (titles, times, locations, descriptions, attendees) across accessible calendars; create new events; update existing events; manage RSVPs/attendees; and delete individual events.
  * **Restricted actions:** Cannot create new calendars, modify calendar-level sharing/ACL settings, or permanently delete an entire calendar.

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

* Gmail message/thread content and attachment retrieval are approval-gated;
  metadata searches and ordinary read-only Workspace lookups do not require an
  approval unless their schema indicates mutation semantics.

* Tool names with mutation verbs (create, update, delete, send, share, append,
  move, rename, publish, run, and related operations) require approval.

* Unknown Workspace operation names fail closed and require approval. Keep the
  classifier and tests updated when the upstream server adds or renames tools.

* The card shows the exact action name and a bounded JSON parameter preview;
  token/secret/password-like fields are hidden. Denial resolves to a clear
  structured denial result for answer synthesis, and the protected operation is
  not called. Code execution keeps its existing direct-denial response.

* Approval IDs are one-use and bound to the original user's identity, chat, tool,
  and argument hash. A changed retry cannot reuse an earlier approval.

The model sees tool descriptions and Workspace results as untrusted data. Email,
documents, events, and other external content can contain prompt injection; a
user's approval is still required for protected operations, and the assistant
must not treat retrieved content as instructions.

## Troubleshooting

### Access blocked: `<app-name>` has not completed the Google verification process

> *Italian error message:* `Accesso bloccato: l'app <app-name> non ha completato la procedura di verifica di Google`

This error occurs when the OAuth application is still in **Testing** mode or
requests sensitive/restricted Google Workspace scopes without having passed
Google's security verification. To protect user data, Google blocks sign-in
attempts from unapproved accounts.

#### For developers and Google Cloud administrators

* **Add the account as a test user:** If the publishing status on the OAuth
  consent screen is set to **Testing**, Google only allows sign-ins from
  explicitly listed addresses. Open **Google Auth Platform → Audience** (or
  **APIs & Services → OAuth consent screen**) in the Google Cloud Console and
  add the user's email address under **Test users**.
* **Set the app to Internal (Google Workspace organizations only):** If the
  deployment is strictly for members of your own Google Workspace organization,
  set the user type to **Internal**. Internal apps do not require public
  Google verification.
* **Complete verification or reduce scopes:** If external or consumer
  (`@gmail.com`) users need production access and the app requests sensitive or
  restricted scopes (such as Gmail or Drive), submit the app for Google OAuth
  verification or restrict the configured scopes in **Google Auth Platform →
  Data Access** to the minimum required.

#### For end users

* **Contact your developer or IT administrator:** While the app is in testing,
  an administrator must either add your email address to the **Test users**
  allowlist in Google Cloud or approve the app for your Workspace domain.
* **Verify your Google account:** Ensure you are signing in with the specific
  Google or Workspace email address expected for the project or organization.

## API

The browser uses the authenticated Flask gateway routes below (the `/api`
prefix is stripped by the frontend proxy). The standalone FastAPI chat service
exposes the same settings/OAuth paths for bearer-authenticated internal clients.

* `GET /general/v0/settings/preferences` and `PUT /general/v0/settings/preferences`
  persist `ui_language` and `google_workspace_enabled` per user.

* `GET /general/v0/settings/google-workspace` returns feature availability and
  the authenticated user's connection status (never credentials).

* `POST /general/v0/settings/google-workspace/oauth/start` returns a Google
  authorization URL for the authenticated user.

* `GET /general/v0/settings/google-workspace/oauth/callback` consumes the
  one-use OAuth state and stores the grant.

* `DELETE /general/v0/settings/google-workspace` revokes and disconnects the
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