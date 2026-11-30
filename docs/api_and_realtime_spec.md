# API Reference & Real-Time Streaming Protocol

The external REST surface is exposed by the FastAPI Gateway (`server/app.py`) through three primary API modules located in `server/api/`: `login.py`, `conversation.py`, and `ingest.py`. Real-time token streaming and multi-agent trace updates are delivered over WebSockets.

---

## Authentication & Authorization Headers

All endpoints except `/login` require a valid Bearer JWT issued by the Authentication Service (`server/src/services/authentication/`):

```http
Authorization: Bearer <access_token>
Content-Type: application/json
```

---

## 1. Authentication API (`server/api/login.py`)

### `POST /login`
Authenticates a user against either the local PostgreSQL user store or enterprise LDAP (`services/authentication/ldap.py`) and returns a signed JWT.

- **Request Body**:
  ```json
  {
    "username": "j.doe",
    "password": "••••••••••••"
  }
  ```
- **Response (`200 OK`)**:
  ```json
  {
    "access_token": "eyJhbGciOiJIUzI1NiIs...",
    "token_type": "bearer",
    "user": {
      "id": "usr_98a7bc12",
      "username": "j.doe",
      "email": "j.doe@enterprise.com",
      "roles": ["user", "analyst"]
    }
  }
  ```
- **Error Responses**: `401 Unauthorized` (invalid credentials), `403 Forbidden` (disabled account), `502 Bad Gateway` (LDAP upstream unreachable).

---

## 2. Conversation & Multi-Agent API (`server/api/conversation.py`)

Manages chat sessions, message turns, document scoping, user feedback, and token usage analytics.

### `GET /conversations`
Lists all conversations owned by the authenticated user (`common/connectors/postgres/chat.py`).

### `POST /conversations`
Creates a new conversation session with optional initial document attachments and workflow configuration.
- **Request Body**:
  ```json
  {
    "title": "Q3 Gearbox Maintenance Analysis",
    "model": "gpt-4o",
    "document_ids": ["doc_101", "doc_102"],
    "workflow": "focus"
  }
  ```

### `GET /conversations/{chat_id}`
Retrieves full message history, attached documents, persisted agent execution traces, and token usage metadata for a specific chat.

### `POST /conversations/{chat_id}/messages`
Submits a user prompt to `QAManager` (`services/chat/qa_manager.py`).
- **Request Body**:
  ```json
  {
    "content": "Compare the torque specifications across the attached manuals and flag anomalies.",
    "document_ids": ["doc_101", "doc_102"],
    "stream": true
  }
  ```
- **Behavior**:
  - Runs input through `pii_redactor.py` and `nemo_guardrails.py` (including prompt-injection screening).
  - Enforces OPA RBAC (`services/authentication/opa.py`) on chat, ingestion, and HITL endpoints.
  - Triggers multi-agent execution (`pydantic_ai` `Agent` orchestration) with HITL gates on write tools (`/hitl/pending`, `/hitl/{approval_id}/approve`, `/hitl/{approval_id}/reject`).
  - Streams incremental tokens and `AgentAction` events over the active WebSocket connection (or returns the full JSON payload if `stream: false`).

### `DELETE /conversations/{chat_id}`
Deletes a conversation and its associated message history.

### `POST /conversations/{chat_id}/messages/{message_id}/feedback`
Submits user thumbs-up/thumbs-down ratings and qualitative comments (`common/connectors/postgres/feedback.py`, wired to `ChatFeedbackDialog.tsx`).
- **Request Body**:
  ```json
  {
    "rating": "positive",
    "comment": "Accurate citations from Section 4.2."
  }
  ```

### `GET /usage`
Returns historical and forecasted token consumption (`client/src/api/usage.ts` & `client/src/lib/tokens/forecast.ts`) backed by `common/connectors/postgres/token.py`.

---

## 3. Document Ingestion & Management API (`server/api/ingest.py`)

Handles file uploads, SharePoint sync triggers, ingestion job status tracking, and corpus management.

### `POST /general/v0/docs/process`
Accepts indexed `multipart/form-data` fields (`file_0`, `visibility_groups_0`, `s3_bucket_0`, and processing options). The request waits for the Temporal extraction and ingestion workflow and then returns its result. The request may include the current Socket.IO `socket_id`; the response is not a background-job submission.

While the request is running, the service emits `docs-progress` to that socket only. Stages are `queued`, `extracting`, `converting`, `analyzing_tables`, `describing_tables`, `chunking`, `embedding`, `stored`, `indexing`, `ready`, and `failed`. The payload is `{ stage, filename, source_id, chunks_count?, error? }`. The shared Redis Socket.IO message queue is what allows Temporal and document-worker processes to publish to the gateway's connected browser.

### `POST /ingest/sharepoint`
Triggers an incremental or full synchronization of configured SharePoint document libraries (`common/connectors/sharepoint/manager.py`).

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

## 5. Internal Microservice Contracts (`common/microservices/schemas.py`)

Internal service-to-service HTTP calls use standardized Pydantic envelopes (`ServiceRequest` / `ServiceResponse`) carrying:
- `traceparent` / `tracestate` W3C OpenTelemetry context headers.
- `X-User-ID` and `X-User-Roles` propagated from the verified JWT so downstream services (`rag`, `md_ingestor`, `chat`) enforce row- and document-level authorization.