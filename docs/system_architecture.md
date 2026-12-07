# System architecture

AskMe uses a React client, independently locked Python services, shared source
packages, and polyglot persistence. The client routes requests directly to the
service that owns each API domain; realtime event delivery has one dedicated
Socket.IO service.

```mermaid
flowchart LR
    UI --> CHAT[Chat FastAPI]
    UI --> KNOWLEDGE[Knowledge FastAPI]
    UI --> RT[Realtime Socket.IO]
    CHAT --> AUTH[Auth FastAPI]
    CHAT --> PG[(PostgreSQL)]
    CHAT --> REDIS[(Redis)]
    KNOWLEDGE --> T[Temporal]
    T --> MAKER[Markdown maker]
    T --> INGEST[Markdown ingestor]
    AUTH --> PG[(PostgreSQL)]
    KNOWLEDGE --> NEO[(Neo4j)]
    INGEST --> NEO
    INGEST --> S3[(SeaweedFS/S3)]
    CHAT -. Socket.IO events .-> REDIS
    INGEST -. progress events .-> REDIS
    REDIS --> RT
    LOCAL[Local filesystem agent] <-->|Authenticated outbound WebSocket| CHAT
```

## Application services

| Service source | Responsibility |
| --- | --- |
| `services/realtime-service/` | Authenticated Socket.IO connections and Redis-backed delivery of chat/document events. |
| `services/auth-service/` | Password authentication, JWT identity lookup, and OPA authorization API. |
| `services/chat-service/` | Chat REST/SSE, multi-agent orchestration, guardrails, HITL, integrations, and Harness `FileSystem`. |
| `services/knowledge-service/` | Document APIs, retrieval, visibility filters, reranking, and workflow submission. |
| `services/md-maker/` | PDF/Office/HTML/image extraction and Markdown conversion. |
| `services/md-ingestor/` | Markdown chunking, embedding, Neo4j indexing, S3 writes, and deletion. |
| `services/temporal-worker/` | Durable extraction, ingestion, and deletion workflow execution. |
| `services/evaluation/` | Ragas and NeMo benchmark API and result storage. |
| `services/local-filesystem-agent/` | User-side Docker process that exposes only one mounted host root over outbound WebSocket. |

See each service's README for its project, lockfile, configuration, and Compose
entry.

## Shared code and settings

`packages/common/src/` holds shared domain and infrastructure modules. The
shared Docker builder copies this source into each service image that uses it;
each image still installs the selected service's own lockfile.

Root `config/` contains the shared settings loader, system/model/user defaults,
OPA policy, and secrets template. Service-specific YAML stays under the owning
service. `ASKME_SERVICE` selects the configuration overlay at runtime.

## Persistence and workflows

- **PostgreSQL** stores accounts, chats, feedback, and usage.
- **Neo4j** stores document chunks, embeddings, and access metadata for hybrid
  retrieval.
- **SeaweedFS/S3** stores uploads, normalized Markdown, and artifacts.
- **Redis** stores short-lived task state and carries cross-process progress.
- **Temporal** persists workflow history and coordinates document activities.
- **OPA** provides deny-by-default policy decisions; service calls fail closed
  when it is unavailable.

The local filesystem agent mounts one dedicated host folder and authenticates
using a per-user token map. Chat exposes only saved grants; mutation tools pause
for explicit approval, and the local agent rechecks the grant and mount boundary.

## Container layout

`docker/docker-compose.yml` builds service-specific images using
`docker/services/Dockerfile.microservice`. Helm uses the combined backend image
assembled by `docker/services/Dockerfile`. The main client entry point
is `http://localhost:5173`. Database and service ports are documented in the
[root README](../README.md). Production deployment uses the Helm chart and
externally managed data services; see the [production guide](production_deployment.md).
