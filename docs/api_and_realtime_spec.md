# API Reference & Real-Time Streaming Protocol

The browser-facing REST surface is exposed by the Flask gateway (`server/app.py`) through three API modules in `server/src/api/`: `login.py`, `conversation.py`, and `ingest.py`. Real-time token streaming and multi-agent trace updates are delivered over Socket.IO. Standalone FastAPI applications also expose internal authentication, chat, RAG, and evaluation services.

---

## Authentication & Authorization Headers

The Flask gateway uses a signed, server-managed session cookie and Flask-Login. API routes must be called with that session cookie. The standalone Authentication FastAPI service at `/login`, `/me`, `/verify`, and `/authorize` uses Bearer JWT authentication instead.

---

## 1. Authentication API (`server/src/api/login.py`)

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

## 2. Conversation & Multi-Agent API (`server/src/api/conversation.py`)

Manages chat sessions, message turns, document scoping, user feedback, and token usage analytics.

The checked-in routes use `/general/v0/chats` as the conversation namespace:

- `GET /general/v0/chats` — lists chats owned by the authenticated user.
- `POST /general/v0/chats` — creates a chat; the payload commonly contains `chat_name`.
- `GET /general/v0/chats/{chat_id}` — retrieves a chat and its persisted messages.
- `PATCH /general/v0/chats/{chat_id}` — updates `chat_name` and/or the conversation array.
- `DELETE /general/v0/chats/{chat_id}` — deletes a chat owned by the authenticated user.
- `POST /general/v0/chats/{chat_id}/invoke` — runs chat orchestration for the submitted prompt and streams progress over Socket.IO.
- `POST /general/v0/chats/{chat_id}/cancel` — cancels an active response for that chat.
- `POST /general/v0/chats/{chat_id}/feedback` — stores feedback for a chat.
- `POST /general/v0/chats/{chat_id}/approvals/{approval_id}` — approves or rejects the exact code-execution request identified by the approval ID.
- `GET /general/v0/chats/{chat_id}/files/{filename}` — downloads a generated Markdown file owned by that chat.
- `GET /general/v0/user_token` — returns the authenticated user's model/token status.

The invoke route runs input through PII and guardrail handling, applies OPA authorization to tool actions, executes specialists through `pydantic_ai`, and streams moderated answer prefixes plus `AgentAction` progress frames over Socket.IO.

---

## 3. Document Ingestion & Management API (`server/src/api/ingest.py`)

Handles file uploads, SharePoint sync triggers, ingestion job status tracking, and corpus management.

### `POST /general/v0/docs/process`
Accepts indexed `multipart/form-data` fields (`file_0`, `visibility_groups_0`, `s3_bucket_0`, and processing options). The request waits for the Temporal extraction and ingestion workflow and then returns its result. The request may include the current Socket.IO `socket_id`; the response is not a background-job submission.

While the request is running, the service emits `docs-progress` to that socket only. Stages are `queued`, `extracting`, `converting`, `analyzing_tables`, `describing_tables`, `chunking`, `embedding`, `stored`, `indexing`, `ready`, and `failed`. The payload is `{ stage, filename, source_id, chunks_count?, error? }`. The shared Redis Socket.IO message queue is what allows Temporal and document-worker processes to publish to the gateway's connected browser.

### `POST /ingest/sharepoint`
Triggers an incremental or full synchronization of configured SharePoint document libraries (`server/src/shared/connectors/sharepoint/manager.py`).

### `GET /general/v0/docs`
Lists indexed documents accessible to the current user (`client/src/api/document.ts`).

### `DELETE /general/v0/docs/{s3_bucket}/{s3_path}/{filename}`
Removes the Markdown data from S3 and deletes the document and associated chunks from the knowledge store.

---

## 4. Real-Time WebSocket Protocol (`SocketProvider.tsx`)

The frontend (`client/src/components/providers/SocketProvider.tsx`) maintains a Socket.IO connection. Chat updates are sent to `chat-{chat_id}`. String events contain the current moderated answer prefix (not private chain-of-thought); object events with `type: "agent-action"` report user-facing agent/tool progress and lifecycle phases. Both are emitted while the model/workflow is running. Final citations and usage arrive in the HTTP response envelope.

| Event Type | Payload Schema | UI Consumer |
| :--- | :--- | :--- |
| `docs-progress` | `{ "stage": "embedding", "filename": "manual.pdf", "source_id": "…" }` | `UploadDocumentsCard.tsx` |
| `chat-{chat_id}` string | Full moderated answer prefix as it grows | `ChatPage.tsx`, `AskPage.tsx` |
| `chat-{chat_id}` object | `{ "type": "agent-action", "phase": "start", "tool_name": "agent_step", "message": "…" }` | `AgentActionRow.tsx`, `PersistentTraceBlock.tsx` |

Model chain-of-thought is not exposed. Progress messages are concise workflow/agent status; generated answer text is checked by output guardrails before each prefix is sent.

---

## 5. Internal Microservice Contracts (`server/src/shared/microservices/schemas.py`)

Internal service-to-service HTTP calls use standardized Pydantic envelopes (`ServiceRequest` / `ServiceResponse`) carrying:
- `traceparent` / `tracestate` W3C OpenTelemetry context headers.
- `X-User-ID` and `X-User-Roles` propagated from the verified JWT so downstream services (`rag`, `md_ingestor`, `chat`) enforce row- and document-level authorization.