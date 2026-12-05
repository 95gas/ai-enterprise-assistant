# System & Microservices Architecture

`ai-enterprise-assistant` is designed as a modular, service-oriented architecture (SOA) where an API Gateway coordinates specialized backend microservices, durable Temporal workers, and polyglot persistence stores.

---

## Architectural Topology

```mermaid
flowchart TB
    subgraph ClientLayer["Client Layer"]
        UI["React SPA (client/)"]
        Nginx["Nginx Reverse Proxy"]
    end

    subgraph GatewayLayer["API Gateway (server/app.py)"]
        GW["Flask Gateway<br/>/login | /conversation | /ingest"]
        WS["Socket.IO Streamer"]
        GR["NeMo Guardrails & PII Redactor"]
    end

    subgraph Microservices["Backend Microservices (server/src/features/)"]
        Auth["Authentication Service<br/>(PostgreSQL + Bearer JWT / RBAC)"]
        Chat["Chat Service<br/>(Multi-Agent Orchestrator & Specialists)"]
        RAG["Hybrid RAG Service<br/>(Vector + Graph + Reranker)"]
        MDMaker["MD Maker Service<br/>(PDF / Office / VLM Parser)"]
        MDIngest["MD Ingestor Service<br/>(Chunker / Embedder / Indexer)"]
        Temporal["Temporal Worker<br/>(Document Workflows & Activities)"]
    end

    subgraph DataLayer["Polyglot Persistence & External Connectors"]
        PG[("PostgreSQL<br/>Users, Chats, Messages,<br/>Tokens, Message Feedback")]
        Neo4j[("Neo4j<br/>Vector + Full-Text Index")]
        S3[("S3 Storage<br/>Raw & Markdown Docs")]
        Redis[("Redis<br/>Task Status + Socket.IO Queue")]
        TemporalServer[("Temporal Server<br/>Workflow History + Task Queues")]
    end

    subgraph ObsLayer["Observability Stack"]
        OTel["OpenTelemetry Collector"]
        Prom["Prometheus"]
        Loki["Loki"]
        Tempo["Tempo"]
        Graf["Grafana Dashboards"]
    end

    UI --> Nginx --> GW
    UI <--> WS
    GW --> GR
    GR --> Auth
    GR --> Chat
    Chat <--> RAG
    RAG --> TemporalServer
    TemporalServer --> Temporal
    Temporal --> MDMaker
    Temporal --> MDIngest

    Auth --> PG
    Chat --> PG
    RAG --> Neo4j
    MDIngest --> Neo4j
    MDIngest --> S3
    MDMaker --> Redis
    MDIngest --> Redis
    GW --> Redis

    GW -. "OTLP logs / traces" .-> OTel
    Microservices -. "Prometheus /metrics" .-> Prom
    OTel --> Loki
    OTel --> Tempo
    Prom & Loki & Tempo --> Graf
```

---

## Core Microservices Breakdown

The document-processing task APIs (`md_maker` and `md_ingestor`) share the task-submission base in `server/src/shared/microservices/` (`base.py` and `schemas.py`). The authentication, chat, knowledge-retrieval, and document-processing services are separate FastAPI applications under `server/src/features/`. These package boundaries are covered by `server/tests/test_service_layout.py` and `server/tests/test_microservices_orchestration.py`.

### 1. API Gateway (`server/app.py`)
- **Role**: Unified external entry point for the React client and external API consumers.
- **Responsibilities**:
  - Mounts public routers (`server/src/api/login.py`, `server/src/api/conversation.py`, `server/src/api/ingest.py`).
  - Enforces request validation, CORS, authentication middleware, and rate/guardrail policies.
  - Exposes Prometheus `/metrics` endpoints and OpenTelemetry trace propagation headers.

### 2. Authentication Service (`server/src/features/authentication/`)
- **Role**: Identity verification, directory federation, and token lifecycle management.
- **Key Modules**:
  - `database.py` & `hashing.py`: Local PostgreSQL credential storage with salted cryptographic password hashing.
  - `jwt_manager.py`: Issuance, verification, and expiration handling of stateless JSON Web Tokens (JWT).
  - `client.py`: Typed internal HTTP client used by the Gateway and sibling services to validate tokens.

### 3. Chat & Multi-Agent Service (`server/src/features/rag/chat/`)
- **Role**: Conversational state management, intent routing to focused specialists, scoped search, file reading, Markdown/code generation, and final-answer streaming.
- **Key Modules**:
  - `app.py`: FastAPI application setup, lifespan initialization, and API router registration.
  - `api/routes/`: Separate authentication, chat, HITL, and system endpoint modules.
  - `api/schemas.py`, `api/common.py`, and `api/dependencies.py`: Request models, shared API helpers, and app-scoped dependencies.
  - `core/service.py` and `core/chat_history.py`: Chat execution, guardrails, file persistence, and conversation context/history management.
  - `agents/`: Composition-based planner, orchestrator, specialists, and final-answer synthesizer.
    - `tools/`: Attachment parsing, document/web search, the SearXNG-backed smolagents tool, and the per-user `google_workspace_mcp` bridge.
   - `shared/agent_runtime/` and `shared/hitl/`: Chat-scoped runtime/events/token accounting and approval handling, including Gmail content reads and Workspace mutations.
   - `api/routes/google_workspace.py`: Preferences and OAuth/account lifecycle for direct bearer-authenticated chat-service clients; the browser-facing equivalents are registered in the Flask gateway's `src/api/conversation.py`.

### 4. Knowledge-Retrieval Service (`server/src/features/rag/knowledge/`)
- **Role**: Knowledge retrieval combining semantic vector search and full-text search over the Neo4j-backed vector index.
- **Key Modules**:
  - `api/app.py` and `api/routes/`: FastAPI setup and separate document,
    ingestion, and retrieval endpoints.
  - `dependencies.py`: Constructs the shared database, storage, model, and vector-retrieval dependencies.
  - `retrieval/retriever.py`: Executes vector and full-text searches with metadata and access-control filters.
  - `retrieval/filters.py`: Builds metadata, group, and document-selection filters.
  - `retrieval/reranker.py`: Cross-encoder / LLM-based relevance scoring to reorder retrieved passages before synthesis.
  - `retrieval/vector_retrieval.py`: Initializes the Neo4j-backed vector index manager.

### 5. Markdown Maker Service (`server/src/features/md_maker/`)
- **Role**: Multi-format document ingestion, structural partitioning, and multimodal enrichment into clean Markdown.
- **Key Modules**:
  - `core/parser/pdf.py`, `core/parser/office.py`, `core/parser/generic.py`: Format-specific extractors for PDFs, DOCX/PPTX/XLSX, and plain text/HTML.
  - `core/partitioner.py`: Logical document segmentation (headings, paragraphs, tables, embedded images, slides).
  - `core/utils/language_detector.py`: Automatic language classification.
  - `core/prompts/`: LLM/VLM prompt templates for describing images (`img_descr.md`), slides (`slide_descr.md`), and language detection (`lang_det.md`).
  - `core/memory/manager.py` & `core/memory/validator.py`: Intermediate state tracking and Markdown schema validation.

### 6. Markdown Ingestor Service (`server/src/features/md_ingestor/`)
- **Role**: Transforms normalized Markdown artifacts into searchable vector embeddings.
- **Key Modules**:
  - `core/chunker.py`: Structure-aware semantic text splitting with configurable overlap.
  - `core/embedder.py`: Batch embedding generation via `server/src/shared/models/`.
  - `core/ingestor.py`: Atomic writes to the Vector Store and S3 artifact storage.

### 7. Temporal Durable Execution Service (`server/src/features/temporal/`)
- **Role**: Guarantees fault tolerance, retries, and state durability for long-running background operations.
- **Key Modules**:
  - `workflows.py`: Document ingestion, batch deletion, extraction, and evaluation workflow definitions.
  - `activities.py`: Activities that submit/poll document microservice tasks and run the evaluation benchmark.
  - `worker.py` & `client.py`: The worker registers document extraction, ingestion, and deletion activities. `EvaluationWorkflow` is registered as a workflow type, but its `run_evaluation_activity` is not registered by this worker, so that workflow cannot currently complete here.

---

## Shared Foundation (`server/src/shared/`)

Shared packages in `server/src/shared/` provide reusable connectors and utilities. Individual services import the components they need:

- **Connectors (`connectors/`)**:
  - `postgres/`: SQLAlchemy/asyncpg repositories for `chat`, `user`, `token`, and per-message feedback (`models.py`, `base.py`).
  - `neo4j/manager.py`: Connection pooling and Cypher query execution.
  - `s3/manager.py`: Bucket operations for raw uploads and parsed Markdown files.
  - `sharepoint/manager.py`: Microsoft Graph / SharePoint document library synchronization.
- **LLM & Model Management (`llm/` & `models/`)**:
  - `llm/manager.py`: Provider-agnostic chat/completion interface configured via `server/config/models.yaml`.
  - `models/manager.py`, `tokenizer.py`: PydanticAI model setup, provider embeddings, and token counting.
- **Document Processing Primitives (`document_processing/`)**:
  - `parser/table.py` & `prompts/table_descr.md`: Converts complex tabular layouts into structured Markdown + natural-language summaries.
- **Prompt Management (`prompt_manager.py`)**:
  - Loader and variable renderer for service-local Markdown templates. Chat-title prompts are configured inline with `llm_chat_name` in `chat.yaml`.

---

## Configuration Architecture (`server/config/`)

Core settings are loaded and validated by `server/config/settings.py`. Evaluation,
S3, and NeMo Guardrails load their configuration files directly:

| Configuration File | Purpose |
| :--- | :--- |
| `system.yaml` | Theme, HTTP port, worker count, device, allowed origins, microservice TTL, and S3 shared-folder structure. |
| `chat.yaml` | Chat history size, web-search and attachment limits, chat-task LLM settings, and the NeMo guardrail LLM/rails. |
| `models.yaml` | Configured chat, embedding, helper, document, and vision models. |
| `ingestion.yaml` | Chunking, date formatting, and private-document limits. |
| `users.yaml` | Default account limits, group mappings, and permission rules. |
| `evaluation.yaml` | Evaluation model, enabled evaluators, metrics, datasets, and result storage. |
| `opa/rbac.rego` | Authorization policy loaded by the Docker Compose OPA service and mirrored into Helm; the application sends decisions to OPA and fails closed if it is unavailable. |

Google Workspace is an opt-in integration configured through environment
secrets, not YAML. The browser-facing OAuth routes are served by the Flask
gateway; the shared chat execution path launches the upstream MCP server with
per-user temporary credentials. See
[Google Workspace Integration](google_workspace_integration.md) for the
credential-isolation and approval flow.
