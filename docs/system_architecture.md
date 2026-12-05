# System architecture

AskMe uses a React client, independently locked Python services, shared source
packages, and polyglot persistence. The Flask gateway remains as a compatibility
surface while the client moves to service-owned APIs.

```mermaid
flowchart LR
    UI[React client] --> GW[Compatibility gateway]
    UI --> CHAT[Chat FastAPI]
    UI --> RAG[Retriever FastAPI]
    CHAT --> AUTH[Auth FastAPI]
    CHAT --> RAG
    RAG --> T[Temporal]
    T --> MAKER[Markdown maker]
    T --> INGEST[Markdown ingestor]
    AUTH --> PG[(PostgreSQL)]
    CHAT --> PG
    RAG --> NEO[(Neo4j)]
    INGEST --> NEO
    INGEST --> S3[(SeaweedFS/S3)]
    CHAT --> REDIS[(Redis)]
    LOCAL[Local filesystem agent] <-->|Authenticated outbound WebSocket| CHAT
```

## Application services

| Service source | Responsibility |
| --- | --- |
| `services/gateway-service/` | Flask/Socket.IO compatibility routes, legacy upload behavior, and browser session integration. Compose retains the service key `server`. |
| `services/auth-service/` | Password authentication, JWT identity lookup, and OPA authorization API. |
| `services/chat-service/` | Chat REST/SSE, multi-agent orchestration, guardrails, HITL, integrations, and Harness `FileSystem`. |
| `services/retriever-service/` | Document APIs, retrieval, visibility filters, reranking, and workflow submission. |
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
service. `ASKME_SERVICE` selects the configuration overlay at runtime. The
gateway loads compatibility overlays for chat, ingestion, and retrieval.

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
`docker/services/Dockerfile.microservice`; the compatibility gateway has a
separate builder at `docker/services/Dockerfile`. The main client entry point
is `http://localhost:5173`. Database and service ports are documented in the
[root README](../README.md). Production deployment uses the Helm chart and
externally managed data services; see the [production guide](production_deployment.md).
