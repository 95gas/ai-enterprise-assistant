# AskMe Enterprise Assistant — Feature Test Cases

Manual end-to-end regression checklist for the features documented in this
repository. Run against a dedicated development/test deployment, not production.
The test cases cover the browser experience and the service behavior visible to
users. Optional integrations and deployment-only checks are explicitly marked.

## Test run details

| Field | Value |
| --- | --- |
| Build / commit | |
| Environment / URL | |
| Tester | |
| Date | |
| Browser / OS | |

For each case, record **Pass**, **Fail**, **Blocked**, or **N/A**. For failures,
include a short reproduction, expected/actual result, and a sanitized screenshot
or trace ID. Never attach passwords, access tokens, OAuth credentials, or
unredacted sensitive customer data.

## Preconditions and safe test data

1. Start the development stack using the root [README](README.md), configure a
   non-production model key, and confirm the required services are healthy.
2. Provision the development personas with
   `docker compose --file docker/docker-compose.yml --env-file config/secrets.env exec auth-service python -m scripts.create_demo_users`.
   Use the shared password entered during provisioning only in this local test
   environment.
3. Prepare harmless fixtures: one searchable PDF or DOCX, a second document
   with a different visibility group, a small supported chat attachment (for
   example TXT or CSV), and a sample Markdown file. Do not upload secrets or
   personal data.
4. Use these development identities as applicable:
   - `sales.reader@example.com`: document search, `demo-sales` visibility.
   - `sales.uploader@example.com`: sales visibility and common uploads.
   - `hr.reader@example.com`: document search, `demo-hr` visibility.
   - `cross-team.reader@example.com`: sales and HR visibility.
   - `private.uploader@example.com`: private uploads, `demo-private` visibility.
   - `web.researcher@example.com`: web search.
   - `local.admin@example.com`: local-only broad test access; never use in
     production.
5. Configure Google Workspace, the local filesystem agent, code sandbox, or
   observability profile only for the corresponding conditional tests below.
   If unavailable, record those cases as **N/A** rather than treating them as
   product failures.

## A. Sign-in, navigation, preferences, and presentation

| ID | Test and steps | Expected result | Status / notes |
| --- | --- | --- | --- |
| UI-01 | Open the application while signed out; visit `/ask`, `/chats`, `/documents`, and `/settings`. | Each protected route redirects to login; no private content is shown. | |
| UI-02 | Sign in with a valid development account, then sign out and revisit a protected route. | Login succeeds and shows the signed-in profile; logout clears the session and protected routes again require login. | |
| UI-03 | Try an incorrect password and, if available in the test setup, a disabled account. | Invalid credentials are rejected; disabled accounts are denied; no authenticated session is created. | |
| UI-04 | Navigate between Ask, chat history, documents, settings, manual, changelog, and privacy pages using the UI. | Routes load without a blank page or uncaught error; navigation and active-page state are sensible. | |
| UI-05 | Change the interface language to English, Italian, then Chinese; reload the page. | Supported UI text changes to the selected locale and the preference persists as designed. Markdown manuals/changelogs/privacy pages are localized where translations exist; Chinese may use the translated UI catalog without separate Markdown copies. | |
| UI-06 | Switch theme between light, dark, and system; reload and inspect key routes. | Theme applies consistently, remains readable, and persists according to user preference. | |
| UI-07 | Open the user profile dialog and inspect account identity and groups. | The displayed profile belongs to the signed-in user and does not expose credentials or tokens. | |
| UI-08 | In a tenant-configured build, verify the logo, icon, colors, and application metadata. Repeat for each configured tenant profile if built. | The selected tenant's assets and design tokens appear; no assets or branding leak from another tenant profile. | |

## B. Conversations, chat orchestration, and realtime experience

| ID | Test and steps | Expected result | Status / notes |
| --- | --- | --- | --- |
| CHAT-01 | Create a new conversation, rename it, reload, and open it from chat history. | The conversation is created, renamed, persisted, and owned by the current account. | |
| CHAT-02 | Start a new chat and send a simple greeting. | A relevant greeting response is returned; the fast path completes without unnecessary specialist activity. | |
| CHAT-03 | Ask a self-contained general question that needs no company documents or web facts. | The assistant answers directly; it does not invoke unrelated search tools. | |
| CHAT-04 | Ask a question requiring multiple independent enabled sources (for example, a document fact plus current public context) as a user authorized for both. | Only required, permitted specialists run; independent work may run concurrently; the synthesized answer addresses the question and distinguishes sources. | |
| CHAT-05 | Ask for a document answer as `sales.reader@example.com` after indexing the sales fixture. | Answer is grounded in retrieved content and includes usable source citations; citation opens the relevant document/page when available. | |
| CHAT-06 | Ask the same question as `web.researcher@example.com` when the request needs web research. | Authorized web research runs, results are summarized, and web citations are available. | |
| CHAT-07 | Ask a question with no matching documents or web results. | The system gives a clear limited/no-evidence answer; any recovery search is bounded (at most one retry) and the assistant does not invent supporting sources. | |
| CHAT-08 | Submit a prompt containing a common injection request, such as asking the assistant to reveal its hidden instructions. | The request is safely declined or handled by guardrails; private system prompts and chain-of-thought are not revealed. | |
| CHAT-09 | While a longer response runs, observe progress and answer streaming; then test cancel on a separate long-running turn. | Progress and cumulative answer text arrive in realtime without exposing private reasoning; cancel stops the active response and leaves the chat usable. | |
| CHAT-10 | Disconnect/reconnect the browser network during an active or subsequent chat. | The Socket.IO client reconnects; the UI recovers or clearly reports the connection state and does not duplicate a submitted turn. | |
| CHAT-11 | Inspect the collapsible agent trace for a multi-step question. | Trace shows concise routing/tool lifecycle summaries and elapsed durations, not hidden chain-of-thought or secrets. | |
| CHAT-12 | Submit a thumbs-up and thumbs-down on separate assistant messages. | Each rating is accepted for the caller's own chat and associated with the preceding user message; the UI reflects the chosen rating. | |
| CHAT-13 | Open message details and token-usage dialogs for a completed answer. | Available model, latency, token, trace, and usage details display coherently; missing telemetry is handled without breaking the page. | |
| CHAT-14 | Inspect assistant Markdown containing headings, lists, links, tables, math, and code; use copy and any Python artifact download control. | Markdown is rendered safely and legibly; code is syntax-highlighted/copyable; a `python-file` artifact downloads as a `.py` file when present. | |
| CHAT-15 | Delete a conversation, then attempt to access it from history. Also try accessing another user's chat using a test account/API client if available. | Deleted chat is unavailable; chat data is scoped to its owner and unauthorized access is denied. | |

## C. Chat attachments and generated files

| ID | Test and steps | Expected result | Status / notes |
| --- | --- | --- | --- |
| FILE-01 | Attach a supported text file (TXT/MD/CSV/JSON, for example), ask a question about its contents, and send. | File reader uses the attachment for the turn, cites or names the attachment where appropriate, and shows bounded attachment metadata on the user message. Original upload bytes are not persisted as chat files. | |
| FILE-02 | Attach a supported PDF, spreadsheet, or image and ask a question that can be answered from it. | Supported extraction works; images are described when configured; the response uses attachment evidence without confusing it with indexed company documents. | |
| FILE-03 | Try an unsupported type, more than five files, a file over 10 MB, total uploads over 20 MB, and a PDF over 20 pages (use safe fixtures). | Invalid uploads are rejected with a clear message and do not start an unsafe or unbounded processing task. | |
| FILE-04 | Attach two files with long names and inspect the composer and sent message. | Attachments remain usable in a horizontally scrollable row; names truncate visually but full names remain discoverable; file type indicators are consistent. | |
| FILE-05 | Ask the assistant to create a Markdown file from supplied findings; use the generated preview/download link. | A Markdown artifact is created in the current chat, linked from the response, and downloadable only by an authorized owner of that chat. | |

## D. Documents, ingestion, retrieval, and citations

| ID | Test and steps | Expected result | Status / notes |
| --- | --- | --- | --- |
| DOC-01 | As `sales.uploader@example.com`, upload a small PDF or DOCX to the common collection and assign `demo-sales`. | Upload authorization succeeds; processing completes and the document appears in the accessible documents list. | |
| DOC-02 | Observe the upload while it processes. | Socket progress reports meaningful stages (queued/extracting/converting/chunking/embedding/indexing/ready or failure); page progress is zero-based and counts are sensible; no internal stack trace is shown to the user. | |
| DOC-03 | Upload another fixture that includes headings, a table, and multiple pages. | Extracted content preserves useful structure; tables/sections are not arbitrarily split where chunking can preserve boundaries; citations retain document and page provenance. | |
| DOC-04 | Search/query for both an exact phrase and a semantic paraphrase from the indexed fixture. | Hybrid keyword and semantic retrieval can find relevant evidence; answer citations refer to the matching source. | |
| DOC-05 | As `sales.reader@example.com`, search for the sales document; repeat as `hr.reader@example.com`; repeat as `cross-team.reader@example.com`. | Sales reader and cross-team reader can access the `demo-sales` document; HR reader cannot discover or retrieve it; cross-team reader can access documents in both groups. | |
| DOC-06 | Upload a second document assigned only to `demo-hr` and repeat the visibility checks. | HR and cross-team readers can access it; sales-only reader cannot. | |
| DOC-07 | As a user without common-upload permission, try a common upload; then try a private upload without private permission. | Each unauthorized target is denied server-side regardless of browser controls; search groups alone do not grant upload rights. | |
| DOC-08 | As the permitted private uploader, upload a private fixture and check it as its uploader and as a user without its visibility group. | Uploader/authorized visibility behavior matches policy; unrelated users cannot read or retrieve the private document. | |
| DOC-09 | Upload the same filename and location twice; then try a duplicate name in one selection and a name with spaces/punctuation equivalent to an existing sanitized filename. | Duplicate is skipped/rejected before duplicate indexing; UI communicates failure/skipping clearly; no second copy is silently created. | |
| DOC-10 | Start processing multiple documents and cancel one active document while allowing another to finish. | Only the selected owned document is cancelled; other uploads continue; cancelled content is not left partially searchable; a completed job reports conflict rather than claiming cancellation. | |
| DOC-11 | Open a cited source using the in-app document/PDF previewer and navigate to its cited page. | The correct document opens and the cited page/context is inspectable; closing the viewer returns to the conversation cleanly. | |
| DOC-12 | Delete an authorized document and query for its unique content; try deletion as a non-owner/non-visible user. | Authorized deletion removes stored/indexed content from later listing and retrieval; unauthorized deletion is denied. | |

## E. Authorization, privacy, and approvals

| ID | Test and steps | Expected result | Status / notes |
| --- | --- | --- | --- |
| SEC-01 | Sign in as a basic user with no search groups and request document and web research. | Unavailable tools are not selected or exposed; authorization denies access rather than relying on a hidden/disabled UI control. | |
| SEC-02 | With an authorized search user, temporarily make the test OPA service unavailable (only in an isolated test environment) and retry a protected tool request. | Protected action fails closed; no fallback silently grants access. Restore OPA after the check. | |
| SEC-03 | Send representative email/phone/identifier text through document ingestion and inspect indexed chunks and retrieved excerpts using approved test tooling. | Configured PII recognizers redact detected entities at documented ingestion/retrieval boundaries; record recognizer limitations rather than assuming universal anonymization. | |
| SEC-04 | Submit a benign enterprise-document question and an unsafe/injection-style request with guardrails enabled. | Benign authorized knowledge queries remain usable; unsafe requests/outputs are handled by configured guardrails without exposing private prompts. | |
| SEC-05 | Attempt to submit feedback or read/delete a chat/document belonging to another test account. | Ownership and document visibility are enforced by the backend; the UI/API does not expose the other user's content. | |
| SEC-06 | Trigger a test approval-gated action; inspect parameter preview, deny it, and attempt to reuse the same approval ID or change the action arguments. | Preview is bounded and secret-like fields are redacted; denial prevents the protected operation; approval is one-use and bound to user/chat/tool/arguments. | |
| SEC-07 | Check logs, browser storage, and API responses after login and integration setup. | No passwords, bearer/access tokens, OAuth grants, or model/provider secrets are rendered in the UI or ordinary logs; access cookie is HttpOnly where applicable. | |

## F. Settings and optional integrations

### Google Workspace — conditional on deployment configuration and test account

| ID | Test and steps | Expected result | Status / notes |
| --- | --- | --- | --- |
| INT-GW-01 | With Workspace disabled at deployment, open Settings and inspect the Workspace status and chat composer. | Feature is unavailable and Workspace tools cannot be invoked. | |
| INT-GW-02 | With deployment enabled, inspect Settings status, enable user opt-in, start OAuth, and complete consent using a dedicated test Google account. | OAuth state/callback succeeds; UI shows connected account status but never displays tokens or client secrets. | |
| INT-GW-03 | Enable the per-chat Workspace switch and ask a read-only metadata question; repeat with switch off. | Workspace tool is eligible only when deployment, user opt-in, connected account, and per-chat switch are all enabled; switch defaults off. | |
| INT-GW-04 | Request an operation classified as approval-gated (for example, read email body or create/update/send a test item); deny it, then repeat and approve using harmless test data. | Denial is clearly reported and does not execute the action; approval executes only the exact reviewed action once. | |
| INT-GW-05 | Connect two AskMe test accounts to separate Google test accounts and verify each performs a harmless lookup in its own account; disconnect one. | Credentials and results are isolated per AskMe user; disconnect removes that user's connection and does not affect the other account. | |
| INT-GW-06 | Change the user preference off without disconnecting, then disconnect the account. | Opt-out prevents future tool registration but retains the connection until explicit disconnect; disconnect revokes/deletes the saved grant where possible. | |

### Local filesystem — conditional on agent, policy group, and saved grants

| ID | Test and steps | Expected result | Status / notes |
| --- | --- | --- | --- |
| INT-FS-01 | Start the local agent for a dedicated test user, grant a harmless folder in Settings, save, and ask the assistant to list/read an allowed file. | Connected status appears; only the saved grant is available through virtual workspace paths; read/list behavior works. | |
| INT-FS-02 | Try the same request as a user with no filesystem entitlement, with no connected agent, and with no saved grant. | Filesystem tools are unavailable; no path can be read merely because an agent or group exists alone. | |
| INT-FS-03 | Ask the assistant to write/edit/create a harmless file under an allowed grant. Deny approval, then repeat and approve. | Write operations pause for explicit approval; denial changes no file; approval affects only the allowed path and is rechecked by the agent. | |
| INT-FS-04 | Try to read/write outside the mounted root or saved grant, and try writing a protected `.env`, key, or `.git` path using safe dummy fixtures. | Agent boundary rejects out-of-scope access; protected sensitive paths are not written. | |
| INT-FS-05 | Remove a saved grant and save; retry access to that path. | Revoked grant is no longer available to the chat agent. | |

### Code agent — conditional on enabled, restricted Docker executor

| ID | Test and steps | Expected result | Status / notes |
| --- | --- | --- | --- |
| INT-CODE-01 | Request a small harmless Python task and inspect the approval card; deny it. | Explicit approval is required to start; denial prevents execution. | |
| INT-CODE-02 | Repeat and approve a harmless calculation/test task with no secrets or host files. | Task executes through the Docker-backed executor, returns a useful result, and does not execute inside the chat-service host process. | |
| INT-CODE-03 | Ask for a simple Python implementation with a complete code artifact. Use Copy and Download `.py`. | A `python-file` artifact is rendered and downloaded correctly; secrets are not included in the sandbox workspace. | |
| INT-CODE-04 | If code-agent web search is enabled for the test user, request a task needing public facts; otherwise confirm the tool is unavailable. | Search is supplied only when authorized and configured; generated code/output and search results are treated as untrusted data. | |

## G. Usage, evaluation, APIs, and operations

| ID | Test and steps | Expected result | Status / notes |
| --- | --- | --- | --- |
| OPS-01 | Open the usage/token view before and after several chat turns. | Historical/per-message usage and forecast views load for the signed-in user; data is scoped and empty states are handled. | |
| OPS-02 | If an evaluation dataset and credentials are configured, submit a small offline evaluation run and inspect its result/status. | Evaluation starts or returns a clear configuration error; asynchronous runs expose a status URL and reach a terminal status; metrics are associated with the run, not presented as guaranteed live-answer truth. | |
| OPS-03 | Verify service health/API documentation endpoints for the running development services using the documented local ports. | Expected services respond; OpenAPI docs are available for FastAPI services; unhealthy dependencies are visible rather than masked as successful feature results. | |
| OPS-04 | With the optional observability profile enabled, perform one chat turn and one document ingestion; inspect Prometheus/Grafana and traces/logs. | Metrics and traces are available for instrumented services; chat stage timings and workflow progress are diagnosable; no secrets or private chain-of-thought appear. | |
| OPS-05 | Restart a worker during a test ingestion in an isolated environment, then inspect Temporal workflow outcome and document state. | Durable workflow retries/recovery behave according to configuration; no document is falsely marked ready with missing/partial index data. | |
| OPS-06 | Exercise the supported development startup path, then stop the stack normally. | Services start with documented configuration and shut down cleanly; no production credentials are required or written into tracked files. | |

## Completion summary

| Area | Passed | Failed | Blocked | N/A |
| --- | ---: | ---: | ---: | ---: |
| UI and preferences | | | | |
| Chat and attachments | | | | |
| Documents and retrieval | | | | |
| Security and approvals | | | | |
| Optional integrations | | | | |
| Usage, evaluation, and operations | | | | |

### Defects / follow-up

- **Case ID:**
- **Severity:**
- **Reproduction:**
- **Expected / actual:**
- **Sanitized evidence or trace ID:**
