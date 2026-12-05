# API Reference & Real-Time Streaming Protocol

The Flask gateway (`services/gateway-service/app.py`) preserves a compatibility
REST and Socket.IO surface through `services/gateway-service/api/`. The React
client also proxies chat and HITL requests directly to `chat-service`, and
retrieval/document requests to `retriever-service`; remaining routes fall back
to the gateway. Each FastAPI service exposes its own OpenAPI document.

---

## Authentication & Authorization Headers

The Flask gateway uses a signed, server-managed session cookie and Flask-Login. API routes must be called with that session cookie. The standalone Authentication FastAPI service at `/login`, `/me`, `/verify`, and `/authorize` uses Bearer JWT authentication instead.

---

## 1. Authentication API (`services/gateway-service/api/login.py`)

### `POST /login`
Authenticates a user against the local PostgreSQL user store and creates a Flask session.

- **Request Body**:
  ```json
  {
    "email": "j.doe@enterprise.com",
    "password": "••••••••••••"
  }
  ```
- **Response (`200 OK`)**:
  ```json
  {
      "id": "usr_98a7bc12",
      "email": "j.doe@enterprise.com",
      "name": "J. Doe",
      "groups": ["document-search-enabled"]
  }
  ```
  - **Error Responses**: `400 Bad Request` (missing fields or already authenticated), `401 Unauthorized` (invalid credentials), `403 Forbidden` (disabled account).

---

## 2. Conversation & Multi-Agent API (`services/gateway-service/api/conversation.py`)

Manages chat sessions, message turns, document scoping, per-message ratings, and token usage analytics.

The checked-in routes use `/general/v0/chats` as the conversation namespace:

- `GET /general/v0/chats` — lists chats owned by the authenticated user.
- `POST /general/v0/chats` — creates a chat; the payload commonly contains `chat_name`.
- `GET /general/v0/chats/{chat_id}` — retrieves a chat and its persisted messages.
- `PATCH /general/v0/chats/{chat_id}` — updates `chat_name` and/or the conversation array.
- `DELETE /general/v0/chats/{chat_id}` — deletes a chat owned by the authenticated user.
- `POST /general/v0/chats/{chat_id}/invoke` — runs chat orchestration for the submitted prompt and streams progress over Socket.IO.
- `POST /general/v0/chats/{chat_id}/cancel` — cancels an active response for that chat.
- `POST /general/v0/chats/{chat_id}/message-feedback` — stores an anonymous thumbs-up (`rating: 1`) or thumbs-down (`rating: -1`) rating for an assistant message and its preceding user message, with a timestamp.
- `POST /general/v0/chats/{chat_id}/approvals/{approval_id}` — approves or rejects the exact code, email-content-read, or Workspace-mutation request identified by the approval ID. The gateway checks both user and chat ownership.
- `GET /general/v0/chats/{chat_id}/files/{filename}` — downloads a generated Markdown file owned by that chat.
- `GET /general/v0/user_token` — returns the authenticated user's model/token status.
- `POST /general/v0/chats/{chat_id}/invoke` accepts `use_google_workspace: true` to enable the Workspace specialist for that turn; it remains false by default.
- `GET /general/v0/settings/preferences` and `PUT /general/v0/settings/preferences` load/save user preferences, including `google_workspace_enabled`.
- `GET /general/v0/settings/google-workspace` returns deployment availability and the caller's account connection status.
- `POST /general/v0/settings/google-workspace/oauth/start` returns a Google authorization URL; Google returns to `GET /general/v0/settings/google-workspace/oauth/callback`.
- `DELETE /general/v0/settings/google-workspace` revokes and disconnects the caller's Google account.

The standalone FastAPI chat service exposes `/hitl/pending` and
`/hitl/{approval_id}/approve|reject`. The browser proxy forwards approval
decisions to these routes before the chat turn resumes. The older gateway
approval route remains for compatibility clients.

The invoke route runs input through PII and guardrail handling, applies OPA authorization to tool actions, executes specialists through `pydantic_ai`, and streams moderated answer prefixes plus `AgentAction` progress frames over Socket.IO. Its final response includes an `attachments` array (`filename` and a bounded `summary`) for uploaded files. The client stores that metadata on the corresponding user-message object in the conversation JSON; the uploaded bytes are not persisted by chat storage.

Feedback submission requires authentication and checks that the chat belongs to the caller. The referenced assistant message must have a preceding user message. Submit `{"message_index": 1, "rating": 1}` (or `-1` for thumbs down); the response contains the rating and UTC timestamp. PostgreSQL appends the two message texts, rating, and timestamp to `anonymous_message_feedback`; it stores no account, chat, message index, or row identifier. Ratings cannot be looked up or updated later, and retained message text may itself contain identifying information. Existing rows in the legacy `message_feedback` table are not migrated or deleted.

---

## 3. Document Ingestion & Management API (`services/gateway-service/api/ingest.py`)

Handles file uploads, SharePoint sync triggers, ingestion job status tracking, and corpus management.

### `POST /general/v0/docs/process`
Accepts indexed `multipart/form-data` fields (`file_0`, `visibility_groups_0`, `s3_bucket_0`, and processing options). The request waits for the Temporal extraction and ingestion workflow and then returns its result. The request may include the current Socket.IO `socket_id`; the response is not a background-job submission.

While the request is running, the service emits `docs-progress` to that socket only. Stages are `queued`, `extracting`, `converting`, `analyzing_tables`, `describing_tables`, `chunking`, `embedding`, `stored`, `indexing`, `ready`, `failed`, and `cancelled`. The payload is `{ stage, filename, source_id, chunks_count?, page_index?, page_count?, error? }`; `page_index` is zero-based and `page_count` is the total page count. The shared Redis Socket.IO message queue is what allows Temporal and document-worker processes to publish to the gateway's connected browser. The response includes completed, failed, and cancelled document names under `data`.

### `POST /general/v0/docs/process/{source_id}/cancel`
Requests cancellation of one queued or active document without stopping the rest of the upload. The authenticated user must have upload permission and own the processing request. Returns `202 Accepted` when cancellation is requested (including an already-requested cancellation), `404 Not Found` when the request is unknown or belongs to another user, and `409 Conflict` when processing has already finished. Cancellation is cooperative: an in-flight extraction or embedding operation may finish before it is observed. The workflow avoids partial vector indexing by staging all pages before the document-level write; if cancellation races with that write, it removes the document's S3 Markdown and vector-store data. Cleanup errors are surfaced as failures.

### `POST /ingest/sharepoint`
Triggers an incremental or full synchronization of configured SharePoint document libraries (`packages/common/src/shared/connectors/sharepoint/manager.py`).

### `GET /general/v0/docs`
Lists indexed documents accessible to the current user (`client/src/api/document.ts`).

### `DELETE /general/v0/docs/{s3_bucket}/{s3_path}/{filename}`
Removes the Markdown data from S3 and deletes the document and associated chunks from the knowledge store.

---

## 4. Real-Time WebSocket Protocol (`SocketProvider.tsx`)

The frontend (`client/src/components/providers/SocketProvider.tsx`) maintains a Socket.IO connection. Chat updates are sent to `chat-{chat_id}`. String events contain the current moderated answer prefix (not private chain-of-thought); object events with `type: "agent-action"` report user-facing agent/tool progress and lifecycle phases. Both are emitted while the orchestrator is running. Final citations and usage arrive in the HTTP response envelope.

| Event Type | Payload Schema | UI Consumer |
| :--- | :--- | :--- |
| `docs-progress` | `{ "stage": "embedding", "filename": "manual.pdf", "source_id": "…", "page_index": 0, "page_count": 3 }` | `UploadDocumentsCard.tsx` |
| `chat-{chat_id}` string | Full moderated answer prefix as it grows | `ChatPage.tsx`, `AskPage.tsx` |
| `chat-{chat_id}` object | `{ "type": "agent-action", "phase": "start", "tool_name": "agent_step", "message": "…" }` | `AgentActionRow.tsx`, `PersistentTraceBlock.tsx` |

Model chain-of-thought is not exposed. Progress messages describe agent activity; generated answer text is checked by output guardrails before each prefix is sent.

---

## 5. Internal Microservice Contracts (`packages/common/src/shared/microservices/schemas.py`)

Internal service-to-service HTTP calls use standardized Pydantic envelopes (`ServiceRequest` / `ServiceResponse`) carrying:
- `traceparent` / `tracestate` W3C OpenTelemetry context headers.
- `X-User-ID` and `X-User-Roles` propagated from the verified JWT so downstream services (`rag`, `md_ingestor`, `chat`) enforce row- and document-level authorization.
