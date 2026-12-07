# Database Storage & Schema

This guide describes where application data is persisted, the schemas currently created by the code, and which stores are transient or external. Configuration comes from `config/settings.py` and the Compose defaults in `docker/docker-compose.yml`; deployments can override these values with environment variables.

## Storage overview

| Store | Data | Persistence and schema |
| --- | --- | --- |
| PostgreSQL | Users, preferences, encrypted per-user Google Workspace grants, chats, anonymous message feedback, token usage, and per-model limits | Relational tables defined by SQLAlchemy in `packages/common/src/shared/connectors/postgres/models.py`. |
| Neo4j | Searchable document chunks, embeddings, and their metadata | `Chunk` nodes with application-supplied properties; vector and full-text indexes are created by the Neo4j connector. |
| S3-compatible object storage | Original documents and extracted Markdown pages | Objects in `users`, `shared`, and `system` buckets; folder paths are object-key prefixes, not relational tables. |
| Redis | Cross-process Socket.IO messaging and temporary document-processing/cancellation state | Ephemeral keys; not the source of truth for users, chats, or indexed content. |
| Evaluation storage | Benchmark run results | JSON files by default; an optional PostgreSQL `evaluation_runs` table. |

Temporal is used to orchestrate ingestion workflows. Its workflow history is managed by the Temporal service, not by the application's PostgreSQL models described below.

## PostgreSQL

Schema changes are versioned with Alembic under `packages/common/src/shared/connectors/postgres/migrations/`. Run `python DB_initialization.py` (the command used by Compose and the Helm pre-upgrade Job) or `alembic upgrade head` before starting services. `PostgresManager.initialize()` now verifies that an Alembic revision exists and never creates or alters tables. The initial migration creates missing tables and baselines existing `create_all` databases; it does not repair drift in already-existing tables. Back up production data and inspect legacy schemas before applying it. The database connection is configured by `DATABASE_URL` or the `POSTGRES_*` settings.

| Table | Columns (type; `*` = primary key) | Constraints and indexes |
| --- | --- | --- |
| `users` | `id` VARCHAR(255)*, `email` VARCHAR(320), `password` TEXT, `name` VARCHAR(255), `groups` JSON, `domain` VARCHAR(255), `permissions` JSON, `last_login` TEXT, `tot_token_limit` INTEGER, `tot_limit_reset_period` VARCHAR(32), `expiring_date_trial` TEXT | `email` is unique and indexed. Collection fields default to empty JSON values; other model defaults are empty strings, zero, or `"day"` as applicable. |
| `chats` | `id` VARCHAR(255)*, `user_email` VARCHAR(320), `chat_name` TEXT, `conversation` JSON, `creation_date` TEXT, `last_edit` TEXT | Indexes on `user_email` and `(user_email, last_edit)`. `conversation` stores the message list as JSON, including optional attachment metadata on user messages. |
| `anonymous_message_feedback` | `user_message` TEXT, `assistant_message` TEXT, `rating` INTEGER, `timestamp` TIMESTAMPTZ | Contains no user ID, chat ID, message index, or row ID. Each submission is appended; submissions cannot be retrieved or updated by chat after saving. |
| `token_usage` | `id` VARCHAR(255)*, `timestamp` TIMESTAMPTZ, `user` VARCHAR(320), `input` INTEGER, `output` INTEGER, `total` INTEGER, `model` VARCHAR(255), `provider` VARCHAR(100), `label` VARCHAR(255) | Indexes on `timestamp`, `user`, `model`, `provider`, and `label`. `total` is recorded as input plus output tokens. |
| `model_limits` | `id` VARCHAR(255)*, `user_email` VARCHAR(320), `provider` VARCHAR(100), `model` VARCHAR(255), `tokens_limit` INTEGER, `limit_reset_period` VARCHAR(32), `resetting_datetime` TEXT | Unique `(user_email, provider, model)`; index on `user_email`. |
| `user_preferences` | `user_email` VARCHAR(320)*, `preferences` JSON | Stores the per-user UI language and Google Workspace opt-in. |
| `google_workspace_accounts` | `user_email` VARCHAR(320)*, `google_email` VARCHAR(320), `encrypted_credentials` TEXT, `connected_at` TIMESTAMPTZ | One encrypted token grant per AskMe account; email index supports status reporting. The Fernet key is deployment-managed and never stored in this table. |
| `google_workspace_oauth_states` | `state` VARCHAR(128)*, `user_email` VARCHAR(320), `code_verifier` TEXT, `return_to` TEXT, `created_at` TIMESTAMPTZ | One-use OAuth state and PKCE verifier, consumed on callback; application code rejects states older than ten minutes. |

The ORM does not declare foreign keys between these tables. Chat ownership is enforced in repository queries, and feedback submissions are checked against the authenticated user's chat before insertion. Compose runs a one-shot `db-migrate` service before application services; Kubernetes runs the migration Job as a Helm pre-install/pre-upgrade hook.

### Chat attachment metadata

Chat uploads are linked to the user message that sent them. The JSON conversation may contain an optional `attachments` array on a user message:

```json
{
  "role": "user",
  "content": "Please review this file",
  "attachments": [
    { "filename": "report.pdf", "summary": "Extracted content preview…" }
  ]
}
```

The summary is normalized and bounded to 6,000 characters—roughly two single-spaced A4 pages, depending on formatting. When the file-reading specialist extracts or describes an attachment during the turn, the longer available extracted description is used; otherwise the summary is a bounded text preview (or a short fallback for content without readable text). This metadata is saved as part of `chats.conversation`, not in a new table or column, so existing databases need no migration. The original bytes of chat-message uploads are processed for the request and are **not** retained in the chat record or object storage. This is distinct from documents uploaded to the knowledge base, whose originals are stored in S3-compatible storage.

Feedback submission still requires an authenticated user and verifies that the referenced chat belongs to them before reading the message text. Only the two message texts, rating, and timestamp are written to `anonymous_message_feedback`. Since the text is retained verbatim, it may itself contain identifying information; this storage design removes account/chat linkage but cannot guarantee that message contents are non-identifying.

Databases that already have the former `message_feedback` table keep it unchanged: `create_all()` does not drop or migrate existing tables. Legacy rows still contain `id`, `chat_id`, `user_email`, `message_index`, message text, rating, and timestamp. The application no longer writes to or reads from that legacy table. Existing rows were intentionally left untouched.

### Evaluation runs (optional)

Evaluation storage is configured separately in `services/evaluation/config/evaluation.yaml`. The default `json` backend writes one `{run_id}.json` file per run under `services/evaluation/data/eval_results` when run locally; Compose sets `EVAL_JSON_DIR` to its mounted evaluation volume. When `storage.backend` is `postgres`, the evaluation service uses the Alembic-provisioned `evaluation_runs` table:

| Column | Type | Notes |
| --- | --- | --- |
| `run_id` | TEXT, primary key | Evaluation run identifier. |
| `backend`, `dataset_name`, `model_name`, `status` | TEXT, NOT NULL | Run summary fields. |
| `started_at`, `finished_at` | TIMESTAMPTZ | Run timing. |
| `payload` | JSONB, NOT NULL, default `{}` | Serialized `EvalRunResult`. |
| `created_at` | TIMESTAMPTZ, default `NOW()` | Used to list recent runs. |

This table is created/baselined by Alembic along with the core application schema. `PostgresEvalStorage` verifies the migration state and performs data queries only; it no longer issues DDL at runtime.

## Neo4j knowledge index

The knowledge store is a property graph, not a fixed relational schema. The application writes one `(:Chunk)` node per indexed text chunk. `packages/common/src/domain/knowledge/vector/manager.py` merges by `id` and sets `text`, `embedding`, and each property from the chunk's `metadata` map. Re-indexing a chunk with the same ID updates that node.

Metadata fields depend on the ingestion source and are not enforced by a Neo4j schema. The ingestion path supplies fields such as `knowledge_source_id`, `filename`, `page_number`, `visibility_groups`, `filetype`, `upload_datetime`, `uploaded_by`, `s3_bucket`, `s3_path`, `s3_page`, `og_filename`, `og_uri`, `source_kind`, and processing configuration. Chunking and table processing may add further metadata, including token counts. These fields support access filtering, document listing/deletion, provenance, and citations.

`Neo4jDBManager.create_vector_store()` creates:

- A vector index named `vector` on `Chunk.embedding`, using cosine similarity and the configured embedding dimension (default 1536).
- A full-text index named `keyword` over `Chunk.text`.

Both use `IF NOT EXISTS`. The index dimension must match the embedding model output. Document removal matches chunks by `s3_bucket`, `s3_path`, and `filename`.

## S3-compatible object storage

`S3DBManager` uses the configured S3 endpoint (SeaweedFS in the local Compose setup) and ensures the `users`, `shared`, and `system` buckets exist. The configured shared folder names are initialized as prefixes in the `shared` bucket.

The current key conventions are:

```text
<bucket>/<s3_path>/original/<original_filename>
<bucket>/<s3_path>/<filename>/markdown/<page_name>
system/failed/<filename>
```

The Markdown pages contain extracted text and are uploaded as `text/markdown`. The original-file key is used by the retrieval API; the actual upload flow determines when and where the original is placed. Neo4j stores the bucket/path/filename metadata used to locate a document and its derived Markdown, rather than storing the Markdown body itself.

## Redis and transient data

Redis is configured by `REDIS_URL` or the `REDIS_*` settings. It carries the Socket.IO message queue for events between processes. Document processing uses Redis hashes keyed as `document-processing:<knowledge_source_id>` with `status` and `owner` fields. The record moves through `active`, `cancel_requested`, and `completed` states and expires after 24 hours; cleanup can delete it sooner. These records coordinate in-flight work and are not durable document metadata.

## Operational notes

- Back up PostgreSQL, Neo4j, and the S3-compatible object store independently; they hold different parts of application data.
- Redis state is short-lived coordination data. Do not rely on it to reconstruct users, chats, documents, or workflow history.
- Compose persists PostgreSQL, Neo4j, SeaweedFS, and Redis data in their respective named volumes.
- Keep secrets in the configured environment/secrets file, not in this documentation.

## Reset local storage

From the repository root, run `.\reset-storage.ps1` to stop the Docker Compose project and permanently remove only the Compose volumes for PostgreSQL, Neo4j, SeaweedFS/S3, Redis, Temporal, and evaluation results. The script also deletes `*.json` files directly inside the configured evaluation `json_dir` under `services/evaluation/`. It does not remove other Compose volumes or non-JSON files. Review the printed targets and confirm the prompt before proceeding; use `.\reset-storage.ps1 -WhatIf` to preview. Stop any application services launched outside Compose before running the reset.

After the script completes, the next app start recreates empty stores. For Compose, run `docker compose --file docker\docker-compose.yml --env-file config\secrets.env up -d`. This reset is explicit and one-shot; later restarts retain newly written data.

## Schema sources

- PostgreSQL ORM models and initialization: `packages/common/src/shared/connectors/postgres/models.py`, `packages/common/src/shared/connectors/postgres/base.py`
- PostgreSQL repositories: `packages/common/src/shared/connectors/postgres/`
- Neo4j indexes and document queries: `packages/common/src/shared/connectors/neo4j/manager.py`
- Neo4j chunk writes: `packages/common/src/domain/knowledge/vector/manager.py`
- S3 key and bucket handling: `packages/common/src/shared/connectors/s3/manager.py`
- Redis cancellation records: `packages/common/src/shared/document_cancellation.py`
- Evaluation storage: `services/evaluation/evaluation/storage.py`, `services/evaluation/config/evaluation.yaml`
