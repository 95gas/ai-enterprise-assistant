# `ai-enterprise-assistant`

**Enterprise Multi-Agent Vector RAG & Conversational AI Platform**

`ai-enterprise-assistant` is a full-stack, microservices-based Retrieval-Augmented Generation (RAG) and agentic AI system built for regulated enterprise environments. It combines **vector and full-text retrieval** over a Neo4j-backed vector index, an orchestrator with focused chat specialists, **multimodal document ingestion**, **NVIDIA NeMo Guardrails & PII redaction**, **durable Temporal workflows**, and a **white-label React/TypeScript web application**.

---

## Table of Contents

- [Key Features](#key-features)
- [Codebase Map](#codebase-map)
- [Architecture at a Glance](#architecture-at-a-glance)
- [System Architecture](#system-architecture)
  - [Microservices](#microservices)
  - [Persistence and Infrastructure](#persistence-and-infrastructure)
  - [Observability: Logs, Metrics, and Traces](#observability-logs-metrics-and-traces)
  - [What Each Pipeline Component Does](#what-each-pipeline-component-does)
  - [Evaluation Pipeline](#evaluation-pipeline)
  - [Redis, Temporal, and Real-Time Progress](#redis-temporal-and-real-time-progress)
- [Repository Structure](#repository-structure)
- [Prerequisites](#prerequisites)
- [Installation](#installation)
- [Configuration Reference](#configuration-reference)
- [How to Run](#how-to-run)
  - [Kubernetes / Helm](#kubernetes--helm)
  - [Minimum Hardware](#minimum-hardware)
  - [Docker Compose](#option-a-full-stack-with-docker-compose-recommended)
  - [Local Development](#option-b-local-development-mode)
- [Running Tests](#running-tests)
- [Detailed Documentation](#detailed-documentation)

## Key Features

- **Multi-Agent Chat Orchestration**: Routes requests to web research, authorized document retrieval, uploaded-file reading, Markdown creation, and code-generation specialists, followed by a dedicated answer synthesizer that streams the user-facing response.
- **smolagents Coding Agent**: OpenRouter-backed CodeAgent uses authorized SearXNG search and runs Python actions/tests in DockerExecutor. Code-agent tasks require approval, and Python artifacts can be downloaded as `.py` files. See [the feature guide](docs/python_code_testing.md).
- **Chat File Analysis**: Attach up to five PDF, TXT, CSV, XLS/XLSX, PNG, JPG/JPEG, WEBP, or BMP files for extraction and summarization (10 MB each, 20 MB total, up to 20 PDF pages).
- **Hybrid Vector Retrieval**: Combines semantic vector similarity and full-text search over the Neo4j-backed vector index, with pre-retrieval RBAC/metadata filtering.
- **Two-Stage Multimodal Ingestion (`md_maker` + `md_ingestor`)**: Parses PDFs, Office suites (`.docx`, `.pptx`, `.xlsx`), and SharePoint repositories into structured Markdown enriched with VLM/LLM image, slide, and table descriptions before indexing chunks and embeddings into the vector store.
- **Durable Workflow Execution**: **Temporal** orchestrates the document extraction, ingestion, and deletion workflows so accepted document-processing runs can retry and recover independently of API request handling.
- **Enterprise Security, Privacy & Guardrails**: Uses local database authentication and signed JWT sessions, automated PII redaction (`pii_redactor`), programmable **NVIDIA NeMo Guardrails**, and document-level RBAC isolation.
- **White-Label & Localized Web Client**: React + TypeScript + Tailwind/Shadcn SPA featuring live agent trace inspection, built-in PDF viewing, token usage forecasting, multi-language support (`en`, `it`, `zh` via Lingui), and white-label tenant builds (`default`, `askme`, `necto`).
- **Full-Stack Observability**: End-to-end OpenTelemetry instrumentation feeding Prometheus, Loki, Tempo, and pre-provisioned Grafana dashboards.

---

## Architecture at a Glance

The platform uses a React and TypeScript client with a Flask/Socket.IO gateway, specialized AI and document-processing services, and dedicated stores for relational data, vectors and graphs, objects, tasks, and workflows.

```mermaid
flowchart LR
    UI["React + TypeScript SPA<br/>White-label UI / chat / uploads"]
    GW["Flask API Gateway + Socket.IO<br/>Auth routing / streaming / metrics"]
    Auth["Authentication Service<br/>Login / JWT / RBAC"]
    Chat["Chat & Multi-Agent Service<br/>Intent routing / agents / HITL"]
    RAG["RAG Service<br/>Retrieval / documents / citation"]
    Maker["MD Maker Service<br/>PDF / Office parsing / OCR / VLM"]
    Ingest["MD Ingestor Service<br/>Chunk / embed / index / delete"]
    PG[("PostgreSQL<br/>Users / chats / feedback / usage")]
    Neo4j[("Neo4j<br/>Chunks / embeddings / graph")]
    S3[("SeaweedFS S3<br/>Raw uploads / Markdown / artifacts")]
    Redis[("Redis<br/>Task status / Socket.IO message queue")]
    Temporal[("Temporal Server + SQLite<br/>Workflow history / schedules / retries")]
    Worker["Temporal Worker<br/>Document activities / polling"]
    Search["SearXNG<br/>Web search"]
    SharePoint["Microsoft SharePoint<br/>Enterprise documents"]

    UI --> GW
    GW --> Auth
    GW --> Chat
    GW --> RAG

    Auth --> PG
    Chat --> PG
    Chat --> RAG
    Chat --> Search
    RAG --> Neo4j
    RAG --> S3
    RAG --> SharePoint

    Maker --> Redis
    Ingest --> Redis
    Maker --> PG
    Ingest --> PG
    Ingest --> Neo4j
    Ingest --> S3

    RAG -->|"Start / wait for workflow"| Temporal
    Temporal --> Worker
    Worker -->|"Extract activity"| Maker
    Worker -->|"Ingest / delete activity"| Ingest
    GW <-->|"docs-progress events"| Redis
    Worker -->|"Progress events"| Redis

    classDef state fill:#eef6ff,stroke:#3772a3,color:#111;
    classDef process fill:#f7f4ff,stroke:#6d4c9f,color:#111;
    class PG,Neo4j,S3,Redis,Temporal state;
    class Auth,Chat,RAG,Maker,Ingest,Eval,Worker process;
```

---

## System Architecture

The platform follows a **gateway + specialized microservices + polyglot persistence** design. The React client does not access databases or storage directly. Requests enter through the Flask/Socket.IO gateway, which authenticates them and routes work to isolated FastAPI services.

```mermaid
sequenceDiagram
    actor User
    participant UI as React SPA
    participant Gateway as Flask / Socket.IO
    participant RAG as RAG Service
    participant T as Temporal
    participant W as Temporal Worker
    participant Maker as MD Maker
    participant Ingest as MD Ingestor
    participant Redis
    participant Neo4j
    participant S3

    User->>UI: Upload documents
    UI->>Gateway: POST /docs/process + socket_id
    Gateway->>RAG: Forward authenticated request
    RAG->>T: Start document-ingestion workflow
    T->>W: Dispatch extraction activity
    W->>Maker: Submit HTTP extraction task
    Maker->>Redis: Store PENDING / PROCESSING / COMPLETED
    W->>Maker: Poll task status
    Maker-->>T: Extraction result + Markdown
    T->>W: Dispatch ingest or delete activity
    W->>Ingest: Submit chunk / embed / index task
    Ingest->>S3: Store Markdown and artifacts
    Ingest->>Neo4j: Store chunks and vector embeddings
    Ingest->>Redis: Update task status
    Ingest-->>T: Ingestion result
    T-->>RAG: Workflow result
    RAG-->>Gateway: Ingested and failed document lists
    Gateway-->>UI: HTTP response

    Maker-->>Redis: Task status updates
    W-->>Redis: docs-progress events
    Redis-->>Gateway: Redis-backed Socket.IO message
    Gateway-->>UI: Live docs-progress event
```

### Microservices

| Service | Responsibility |
| :--- | :--- |
| **API Gateway** (`server/app.py`) | External entry point, CORS, API routing, JWT verification, Socket.IO streaming, and Prometheus/OpenTelemetry integration. |
| **Authentication** (`server/src/features/authentication/`) | Local database login, password verification, signed JWT issuance and validation, authorization lookup, and OPA/RBAC policy enforcement. |
| **Chat** (`server/src/features/rag/chat/`) | Standalone chat app: chat CRUD, conversation history, token/feedback tracking, PII redaction, NeMo guardrails, specialist-agent routing, answer streaming, human-in-the-loop approvals, and opt-in Google Workspace MCP access. |
| **Knowledge Retrieval** (`server/src/features/rag/knowledge/`) | Standalone retrieval app: document listing/retrieval/deletion, dense vector plus full-text retrieval, metadata/RBAC filtering, reranking, Markdown page access, and Temporal ingestion submission. |
| **MD Maker** (`server/src/features/md_maker/`) | Converts PDF, Office, text, HTML, and image inputs into structured Markdown. It handles layout partitioning, OCR, language detection, and table/image/slide descriptions. |
| **MD Ingestor** (`server/src/features/md_ingestor/`) | Splits Markdown into semantic chunks, generates embeddings, writes chunks and vectors to Neo4j, stores Markdown/artifacts in S3, and performs batch deletion. |
| **Temporal Worker** (`server/src/features/temporal/`) | Executes registered document extraction, ingestion, and deletion activities. Activities poll microservice task endpoints and send Temporal heartbeats. The evaluation workflow is defined but its activity is not registered by this worker. |
| **Evaluation** (`server/src/features/evaluation/`) | Runs Ragas and optionally NeMo RAG benchmarks and stores reports as JSON or through the configured evaluation storage backend. |

The legacy Flask server remains as a backward-compatible entry point. The Docker Compose topology also runs the isolated FastAPI services above, while the legacy server is gradually retained for compatible routes and schema initialization.

### Persistence and Infrastructure

| Store | What it stores | Durability and role |
| :--- | :--- | :--- |
| **PostgreSQL** | Users and password hashes, groups and permissions, chats and conversation JSON, feedback, token usage, and per-model limits. | Durable relational source of truth for identity and application state. |
| **Neo4j** | Document chunks, chunk metadata, provenance fields, access-control metadata, full-text fields, and vector embeddings. | Durable hybrid search and knowledge graph. RAG combines vector similarity with Neo4j full-text search and reranking. |
| **SeaweedFS / S3** | Original uploaded files, normalized Markdown, extracted images/tables/slides, and document artifacts. | Durable object storage for content that is too large or unsuitable for relational/graph records. |
| **Redis** | Short-lived `task:{task_id}` records for microservice execution, plus the shared Socket.IO message queue used to deliver `docs-progress` events across processes. | Fast, shared runtime state. Task records have a TTL. Redis is not the durable workflow queue: in-process `FastAPI.BackgroundTasks` can still be lost by a restart. |
| **Temporal** | Workflow definitions, workflow inputs/results, activity state, event history, retries, heartbeats, and workflow identities. | Durable execution engine for long-running work. Compose uses a development server with a local SQLite database file; production should use a persistent production Temporal cluster. |
| **SearXNG** | Search configuration and, when enabled, its local search cache. | Web-search connector used by the chat orchestrator; it is not an application database. |
| **Evaluation storage** | Benchmark reports and run summaries, typically JSON files in the evaluation volume or the configured backend. | Evaluation artifacts and regression results. |

PostgreSQL, Neo4j, S3, Redis, and Temporal are all independently replaceable backing services. The local Docker Compose volumes preserve their data across container restarts, but production deployments should use managed or externally managed persistent services.

### Observability: Logs, Metrics, and Traces

Grafana is the visualization and query interface; it does not store application logs, metrics, or traces. Those are stored by Loki, Prometheus, and Tempo respectively:

```mermaid
flowchart LR
    Apps["Flask Gateway + backend services"]
    Collector["OpenTelemetry Collector"]
    Prometheus[("Prometheus<br/>Metrics")]
    Loki[("Loki<br/>Logs")]
    Tempo[("Tempo<br/>Traces")]
    Grafana["Grafana<br/>Dashboards and queries"]

    Apps -->|"OTLP logs and traces"| Collector
    Apps -->|"/metrics scrape"| Prometheus
    Collector -->|"Metrics exporter :8889"| Prometheus
    Collector -->|"OTLP HTTP"| Loki
    Collector -->|"OTLP gRPC"| Tempo
    Prometheus --> Grafana
    Loki --> Grafana
    Tempo --> Grafana
```

### What Each Pipeline Component Does

| Component | Role in the pipeline |
| :--- | :--- |
| **Application instrumentation** | The Flask gateway and FastAPI services measure request counts, status codes, and latency and expose them at `/metrics`. When `OTEL_ENABLED=true`, the Flask gateway also creates OpenTelemetry traces and sends logs from the `ask.telemetry` logger. |
| **OpenTelemetry Collector** | Receives OTLP telemetry from instrumented applications, batches it, then routes traces to Tempo and logs to Loki. It also exposes a Prometheus exporter endpoint on port `8889`. |
| **Prometheus** | Periodically scrapes service `/metrics` endpoints and the Collector's `:8889` endpoint, stores numeric time-series data, and evaluates PromQL queries for dashboards and alerts. |
| **Loki** | Receives log records from the Collector, indexes their labels, and stores log content for filtering and search with LogQL. |
| **Tempo** | Receives distributed trace spans from the Collector and stores them so requests can be inspected as end-to-end timelines across instrumented components. |
| **Grafana** | Queries Prometheus, Loki, and Tempo as configured data sources, and displays their results in dashboards and Explore. Grafana stores its own configuration/state, not the telemetry. |

In the current setup, application metrics are exposed for Prometheus to scrape directly; they are not sent from the application SDK to the Collector's OTLP metrics receiver. The Collector's Prometheus exporter endpoint is separately scraped by Prometheus.

In the Docker Compose observability profile, each backend persists its data in a named volume:

| Component | Data | Container path | Compose volume |
| :--- | :--- | :--- | :--- |
| **Prometheus** | Scraped application and collector metrics (including HTTP request counts/latency and configured chat/RAG metrics). | `/prometheus` | `prometheusdata` |
| **Loki** | Application log records received over OTLP. | `/loki` (chunks and indexes) | `lokidata` |
| **Tempo** | Distributed trace WAL and blocks. | `/var/tempo` | `tempodata` |
| **Grafana** | Grafana's own database, users, and state. Provisioned data sources and dashboards are mounted read-only from the repository. | `/var/lib/grafana` | `grafanadata` |

Prometheus scrapes service `/metrics` endpoints every 15 seconds and also scrapes the Collector's Prometheus exporter on port `8889`. When `OTEL_ENABLED=true`, the Flask gateway exports traces and logs from the `ask.telemetry` logger through OTLP to the Collector. The Collector routes logs to Loki and traces to Tempo; Grafana is provisioned with Prometheus, Loki, and Tempo data sources.

The application's `DebugLogger` also writes daily log files under the platform cache directory and prints to the process console. In containers, the file cache is not mounted as a persistent Compose volume; container console output can be inspected with `docker compose logs`. The observability stack is optional and must be started with the Compose `observability` profile. The local filesystem-backed Loki and Tempo stores are suitable for development, not distributed production retention or high availability.

### Evaluation Pipeline

The evaluation service is a separate FastAPI application (`server/src/features/evaluation/app.py`), exposed by Docker Compose on port `8012`. It benchmarks supplied test samples; it does **not** currently intercept or score every live chat request.

```mermaid
flowchart LR
    Caller["REST caller"] --> API["Evaluation API<br/>:8012"]
    Temporal["Temporal workflow<br/>(defined in code)"] -. "activity path is not<br/>registered in current worker" .-> Activity["run_evaluation_activity"]
    API --> Runner["BenchmarkRunner"]
    Activity -.-> Runner
    Config["evaluation.yaml<br/>model / metrics / datasets / storage"] --> Runner
    Dataset["Named YAML dataset<br/>question / answer / contexts / reference"] --> Runner
    Runner -->|"concurrently"| Ragas["RagasEvaluator<br/>RAG quality metrics"]
    Runner -->|"concurrently"| Nemo["NemoEvaluatorClient<br/>external NeMo service"]
    Ragas --> Results["EvalRunResult(s)<br/>scores / samples / status"]
    Nemo --> Results
    Results --> Storage["JSON files (default)<br/>or PostgreSQL"]
    Storage --> ReadAPI["GET /evaluate/results<br/>GET /evaluate/results/{run_id}"]
```

**What each part does:**

| Part | Responsibility |
| :--- | :--- |
| **Evaluation API** | Accepts evaluation requests and exposes health, trigger, list, and detail endpoints. `POST /evaluate/ragas`, `/evaluate/nemo`, and `/evaluate/run` are the Ragas, NeMo, and combined entry points. `async_run=false` runs in the request; asynchronous requests use FastAPI `BackgroundTasks` in the evaluation process. Currently, the asynchronous branches of `/evaluate/ragas` and `/evaluate/nemo` also dispatch the combined runner; use `async_run=false` for their backend-specific synchronous behavior. |
| **Configuration and dataset loader** | `server/config/evaluation.yaml` chooses the evaluator model, enabled backends, metrics, benchmark tasks, dataset names, storage backend, and regression threshold. Dataset names resolve to YAML files under `server/config/evaluation/datasets/`; each sample may provide a question, `ground_truth`, predicted `answer`, `contexts`, and provenance IDs. |
| **BenchmarkRunner** | Loads samples, starts all enabled evaluators concurrently, persists each backend's result, combines scores into a report summary, then compares completed scores with previous runs. A metric drop larger than the configured `regression_threshold` (currently `0.05`) is recorded as a regression in result metadata and logged. |
| **RagasEvaluator** | Converts samples to Ragas single-turn examples and computes configured RAG quality scores. Defaults are faithfulness, answer relevancy, context precision, and context recall. Its configured LLM is used to judge samples; the evaluator uses the supplied answer/context rather than obtaining them from the live RAG service. |
| **NemoEvaluatorClient** | Sends the samples and configured benchmark tasks to the separately deployed NVIDIA NeMo Evaluator REST API, polls its job to completion, and records the returned scores. Compose defaults to `http://localhost:8010`; set `NEMO_EVALUATOR_URL` to the reachable evaluator service. If NeMo is unavailable, its result is marked failed while the runner can still return the Ragas result. |
| **Evaluation storage** | Stores one `EvalRunResult` per backend, including aggregate scores, per-sample details, timestamps, and errors. The current config selects JSON files under `data/eval_results`; PostgreSQL via an `evaluation_runs` table is an alternative. Compose mounts the `eval_results` volume at `/app/data/eval_results`; the runner reads the storage backend and path from `evaluation.yaml`, so keep `storage.json_dir` aligned with the mount (the `EVAL_STORAGE_BACKEND` and `EVAL_JSON_DIR` Compose variables are not currently read by `BenchmarkRunner`). |
| **Temporal path** | `EvaluationWorkflow` and `run_evaluation_activity` are defined and call the same benchmark runner. However, the current `run_microservices_worker` registers only extraction, ingestion, and deletion activities—not `run_evaluation_activity`—so evaluation is not currently executable through that worker. The evaluation service's asynchronous API path is process-local `BackgroundTasks`, not Temporal. No nightly Temporal schedule is automatically registered. |

**Metrics and why they are measured:**

| Evaluator / metric | What it measures | Why it is useful |
| :--- | :--- | :--- |
| **Ragas — faithfulness** | Whether claims in the generated answer are supported by the supplied retrieved context. | Detects answers that hallucinate beyond the evidence provided to the model. |
| **Ragas — answer relevancy** | Whether the answer addresses the user's question rather than drifting or giving irrelevant content. | Checks usefulness and focus, even when an answer is factually plausible. |
| **Ragas — context precision** | How much of the retrieved context is relevant to answering the question/reference. | Indicates retrieval noise: low precision means irrelevant chunks may be consuming context and distracting generation. |
| **Ragas — context recall** | How much of the information needed for the reference answer is present in retrieved context. | Detects missing evidence and retrieval gaps that can prevent a complete answer. |
| **NeMo — `custom_qa` (`qa`)** | A configurable question-answering benchmark; the app submits question, reference answer, predicted answer, and context, then records metrics returned by the external evaluator. | Provides an additional QA benchmark implementation; the exact metric names and scoring behavior are determined by the deployed NeMo Evaluator. |
| **NeMo — `mmlu` (`mmlu`, 5 few-shot examples)** | A configured MMLU task, with few-shot examples supplied to the NeMo service. | Tests broader subject knowledge using a standardized benchmark, complementing RAG-specific grounding and retrieval checks. |

Ragas runs the four metrics enabled in `server/config/evaluation.yaml` by default; the request can select a subset. The NeMo client does not calculate the NeMo scores itself: it submits a job, polls the external service, and extracts numeric metrics from its response. The `MetricName` schema also lists `context_utilization`, `mt_bench`, `accuracy`, `f1`, and `exact_match`, but these are not part of the current default Ragas configuration.

**Current dataset limitation:** the bundled `default.yaml` has questions and reference answers, but no predicted answers or retrieved contexts. The loader defaults those missing values to an empty answer and empty contexts; it does not generate an answer or call the chat/RAG pipeline. For meaningful RAG scores, populate the dataset with answers and contexts or add a generation/retrieval step before evaluation. The bundled examples are general QA, not multiple-choice MMLU samples, so use an MMLU-compatible dataset/payload when relying on that benchmark.

Results can be listed with `GET /evaluate/results` (optionally filtered by backend/status) or fetched by individual run ID with `GET /evaluate/results/{run_id}`. A combined benchmark report groups those individual backend runs, while storage persists the individual runs; the `report_id` returned by the combined endpoint is not itself an individual stored run ID.

### Redis, Temporal, and Real-Time Progress

**Redis** is used in two runtime roles:

1. Microservices use `server/src/shared/microservices/base.py` to save task status and results under `task:<task_id>`. The Temporal activity helper polls `/tasks/<task_id>` every few seconds and uses `TASK_TTL` as the task lifetime.
2. `src/shared/realtime.py` uses Redis as the Flask-SocketIO message queue. This lets extraction and ingestion processes publish document progress to the correct browser socket even though the processes are separate from the gateway.

**Temporal** coordinates multi-service work:

- The RAG service starts a workflow and waits for its result.
- `DocumentIngestionWorkflow` runs extraction for fast/full modes, then optional deletion, then ingestion.
- `DocumentBatchDeleteWorkflow` and `DocumentExtractionWorkflow` cover narrower operations.
- `EvaluationWorkflow` is defined, but the current worker does not register its benchmark activity, so it cannot currently run on that worker.
- `ask-agent-loop` can run bounded multi-step agent activities through a separate task queue.
- Activities retry according to workflow retry policies, while heartbeats show progress when a microservice task is still polling.

The two systems complement rather than replace each other: Redis provides fast shared status and realtime fan-out, while Temporal preserves workflow history and makes retried, long-running execution durable.

## Repository Structure

```text
ai-enterprise-assistant/
├── client/                     # React + TypeScript + Vite SPA frontend
│   ├── config/                 # White-label tenant configurations (default, askme, necto)
│   └── src/                    # Components, API clients, Lingui locales (en/it/zh), routes
├── docker/                     # Dockerfiles, docker-compose.yml & observability stack
│   └── observability/          # OpenTelemetry Collector, Prometheus, Loki, Tempo, Grafana
├── docs/                       # Detailed architecture, API, RAG, security & ops documentation
├── server/                     # Python 3.11 FastAPI backend & microservices
│   ├── config/                 # YAML service configs, prompts, guardrails & secrets templates
│   ├── scripts/                # Administrative utilities (create_user.py)
│   ├── src/
│   │   ├── api/                # Public Gateway routers (/login, /conversation, /ingest)
│   │   ├── domain/             # Knowledge/provenance and core user/domain schemas
│   │   ├── features/           # Authentication, chat, evaluation, retrieval, ingestion, and Temporal applications
│   │   │   ├── rag/            # RAG-related apps; chat and retrieval remain independently runnable
│   │   │   │   ├── chat/       # Chat app, agents, components, and schemas
│   │   │   │   └── knowledge/           # API routes, dependency composition, and retrieval implementation
│   │   │   ├── md_maker/       # Core parsers, partitioning, memory, and language utilities
│   │   │   └── md_ingestor/    # Core chunking, embedding, and ingestion logic
│   │   └── shared/             # DB/S3/Neo4j connectors, LLMs/models, privacy, and telemetry
│   └── tests/                  # Automated Pytest unit & integration suite
└── start-dev.ps1               # Windows local development multi-service launcher
```

---

## Prerequisites

Ensure the following tools are installed on your machine before proceeding:

- **Docker** (`24.0+`) & **Docker Compose** (`v2.20+`) — required for containerized deployment and backing infrastructure (PostgreSQL, Neo4j, SeaweedFS S3, Redis, Temporal, Observability).
- **Python** (`3.10+`) & **[`uv`](https://docs.astral.sh/uv/)** — required for local backend development and running the test suite.
- **Node.js** (`18+` or `20+`) & **Yarn** (`1.22+`) — required for local frontend development and building white-label bundles.

---

## Installation

### 1. Clone the Repository
```bash
git clone <repository-url>
cd ai-enterprise-assistant
```

### 2. Initialize Environment & Secret Templates
```bash
# Shared environment for Docker Compose and local PowerShell runs
cp server/config/secrets.env.example server/config/secrets.env
```

The default model configuration uses OpenRouter's `openai/gpt-6-luna` model
for chat and `qwen/qwen3-embedding-8b` for embeddings. Each task's model is
configured in its corresponding YAML file under `server/config/`; there is no
runtime model picker. Set a free
`OPENROUTER_API_KEY` from https://openrouter.ai/settings/keys in
`server/config/secrets.env` before starting the services. The gateway initializes
its default model during startup and will exit if this key is missing.

### 3. Install Local Dependencies *(Optional — for Local Development)*
If you plan to run the backend or frontend outside Docker:

```bash
# Install Python backend dependencies via uv
cd server
uv sync --locked
cd ..

# Install frontend dependencies via Yarn and apply a tenant profile
cd client
yarn install
cp config/default/.env .env
cd ..
```

---

## Configuration Reference

All runtime behavior, model providers, storage connectors, safety policies, and white-label branding are configurable without modifying source code.

### 1. Secrets & Environment Variables (`server/config/secrets.env`)
Use this single file for local application runs and Docker Compose:
- **LLM & VLM Provider Keys**: API keys and base URLs for OpenRouter (including the configured chat and embedding models), OpenAI, Azure OpenAI, or self-hosted vLLM endpoints.
- **Relational & Graph Databases**: PostgreSQL connection credentials (`POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`) and Neo4j credentials (`NEO4J_USERNAME`, `NEO4J_PASSWORD`, `NEO4J_DATABASE`). For the local Neo4j Community container, use the default database name `neo4j`, the required admin username `neo4j`, and a password of at least 8 characters. If the Neo4j data volume has already been initialized, configure the credentials already stored in that database; changing `NEO4J_AUTH` does not reset them.
- **Object Storage & SharePoint**: SeaweedFS / S3 credentials (`S3_ACCESS_KEY`, `S3_SECRET_KEY`) and optional Microsoft SharePoint / Graph API credentials (`SHAREPOINT_TENANT_ID`, `SHAREPOINT_CLIENT_ID`, `SHAREPOINT_CLIENT_SECRET`, `SHAREPOINT_SITE_URL`).
- **Authentication**: `JWT_SECRET`, token expiration TTL, PostgreSQL user credentials, and local password-hashing settings.
- **Temporal & Observability**: Temporal server address/namespace (`TEMPORAL_ADDRESS`, `TEMPORAL_NAMESPACE`) and OpenTelemetry toggles (`OTEL_ENABLED`, `OTEL_EXPORTER_OTLP_ENDPOINT`).

### 2. Backend Service Configurations (`server/config/`)
Backend settings live in `server/config/`. Core settings are validated by
`server/config/settings.py`; evaluation, S3, and NeMo Guardrails load their
configuration directly:

| Configuration File | What You Can Configure |
| :--- | :--- |
| **`system.yaml`** | Theme, HTTP port, worker count, device, allowed origins, microservice TTL, and S3 shared-folder structure. |
| **`chat.yaml`** | Chat models and prompts, NeMo guardrail LLM and rails, chat history, web-search, and attachment limits. |
| **`models.yaml`** | Model providers and the configured chat, embedding, helper, document, and vision models. |
| **`ingestion.yaml`** | Chunking, date formatting, and private-document limits. |
| **`users.yaml`** | Default account limits, group mappings, and permission rules. |
| **`evaluation.yaml`** | Evaluation model, enabled evaluators, metrics, datasets, and result storage. |

### 3. Frontend & White-Label Configuration (`client/config/`)
The React client supports multi-tenant white-labeling via profile folders under `client/config/` (`default`, `askme`, `necto`):
- **`client/config/<tenant>/.env`**: Configure `VITE_API_BASE_URL`, WebSocket endpoint, default UI language (`en`, `it`, `zh`), and tenant display metadata.
- **`client/config/<tenant>/src/index.css`**: Customize CSS color tokens, typography, and brand theme variables.
- **`client/config/<tenant>/public/{logo.svg,icon.svg}`**: Replace brand logos and browser favicons.
- **`client/config/<tenant>/nginx.conf`**: Customize reverse-proxy routes, caching headers, and SPA fallback rules for production builds.

---

## How to Run

### Kubernetes / Helm

The Helm chart at `deploy/helm/ai-enterprise-assistant` deploys the static
frontend, Flask/Socket.IO gateway, API services, and Temporal worker as
independently configurable workloads. It supports ingress/WebSockets, probes,
resource requests/limits, gateway CPU autoscaling, and Secret-based configuration.
CodeAgent execution additionally requires a dedicated, restricted Docker daemon;
see the [production deployment guide](docs/production_deployment.md).

The chart expects **external** PostgreSQL, Redis, Neo4j, S3-compatible storage,
and a production Temporal cluster; it does not install stateful infrastructure.
Create the Kubernetes Secret (including a stable shared `FLASK_SECRET_KEY`),
configure external service endpoints and image tags in a private values file,
then install:

```bash
helm upgrade --install askme deploy/helm/ai-enterprise-assistant \
  --namespace askme --create-namespace \
  --values path/to/private-values.yaml
```

Build and publish the backend and production frontend images before installing.
The chart's database hook currently runs SQLAlchemy table initialization, not
versioned schema migrations. Remaining FastAPI `BackgroundTasks` are
process-local and may be interrupted by pod restarts; only work fully moved to
Temporal is restart-durable.

See the [Helm deployment guide](deploy/helm/ai-enterprise-assistant/README.md)
for image builds, Secret contents, ingress/TLS, shared storage, optional code
runner setup, and operational caveats. Docker Compose remains the local
development and single-host option.

For a provider-by-provider production walkthrough covering GKE, EKS, AKS,
Docker image publishing, managed dependencies, and Kubernetes operations, see
the [Production Deployment Guide](docs/production_deployment.md).

### Minimum Hardware

For the full Docker Compose stack using hosted model APIs:

| Resource | Practical minimum |
| :--- | :--- |
| CPU | 4 64-bit CPU cores |
| RAM | 16 GB system RAM; allocate about 12 GB to Docker and use `docker-compose.lowmem.yml` |
| Free disk | 50 GB for Docker images, build cache, and application data; allow more for uploaded documents |
| GPU | Not required when using hosted model APIs |
| Software | 64-bit Windows, macOS, or Linux with Docker Engine/Desktop and Docker Compose v2 |

These are recommended minimums for a local development deployment, not production sizing guarantees. Keep the optional observability profile disabled on a 16 GB machine. Running models locally through vLLM requires additional memory and, depending on the model, a compatible GPU; size that hardware for the selected model.

### Option A: Full Stack with Docker Compose (Recommended)

1. **Build and launch all core services** (Frontend, API Gateway, Microservices, PostgreSQL, Neo4j, SeaweedFS S3, Redis, Temporal, and SearXNG for web search):
   ```bash
   docker compose --env-file server/config/secrets.env -f docker/docker-compose.yml up -d --build
   ```
   The backend microservices share one image, which Compose builds once. The first build can take a while while Python dependencies and language data are installed; later source-only changes can reuse those dependency layers. Docker build contexts exclude local virtual environments and generated frontend files.

   To rebuild and restart after changing client or backend code, run the same command again. SearXNG uses an upstream image, not a local build. Its settings file is mounted from `docker/searxng/settings.yml`; restart SearXNG after editing that file so it reloads the configuration:
   ```bash
   docker compose --env-file server/config/secrets.env -f docker/docker-compose.yml restart searxng
   ```
   To refresh the SearXNG image too, pull it before bringing the stack up:
   ```bash
   docker compose --env-file server/config/secrets.env -f docker/docker-compose.yml pull searxng
   docker compose --env-file server/config/secrets.env -f docker/docker-compose.yml up -d --build
   ```

   On memory-limited machines, use the low-memory override instead of the command above:
   ```bash
   docker compose --env-file server/config/secrets.env -f docker/docker-compose.yml -f docker/docker-compose.lowmem.yml up -d --build
   ```

   To also start the **Observability stack** (OpenTelemetry Collector, Prometheus, Loki, Tempo, and Grafana), enable the `observability` profile:
   ```bash
   docker compose --env-file server/config/secrets.env -f docker/docker-compose.yml -f docker/docker-compose.lowmem.yml --profile observability up -d --build
   ```
   Set `OTEL_ENABLED=true` only when this profile is running; otherwise keep it false to avoid exporter retries to an unavailable collector. The low-memory override recommends leaving observability off.

2. **Create demo user accounts**:
   The `server` container automatically runs `python DB_initialization.py` on startup. Confirm it is running with `docker compose ... ps`. Use the same Compose files you used to start the stack; the examples below include the low-memory override. Omit `-f docker/docker-compose.lowmem.yml` if you started the standard stack.
   ```bash
   # Demo account: server/config/users.yaml assigns demo-full-access by email;
   # Rego grants that group web and document search. This command grants uploads.
   docker compose --env-file server/config/secrets.env -f docker/docker-compose.yml -f docker/docker-compose.lowmem.yml exec -it server python -m scripts.create_user --email demo-full@gmail.com --name "Demo Full Access" --groups demo-readers --upload-common --upload-private

   # Limited: can search demo-reader documents and upload to the common collection,
   # but cannot use the web or upload to the private collection
   docker compose --env-file server/config/secrets.env -f docker/docker-compose.yml -f docker/docker-compose.lowmem.yml exec -it server python -m scripts.create_user --email demo-limited@gmail.com --name "Demo Limited" --groups document-search-enabled,demo-readers --upload-common
   ```
   Each command prompts for a password. Sign in with the corresponding email and password you entered. Tool access is granted by the OPA policy in `server/config/opa/rbac.rego`: `demo-full-access` grants both web and document search, `web-search-enabled` grants web search, and `document-search-enabled` grants document search. Docker Compose starts the OPA container and points the backend services at it; authorization fails closed if OPA is unavailable. The `demo-full@gmail.com` entry in `server/config/users.yaml` adds the full-access group automatically when that account signs in. Assign these groups through the user's group configuration; there are no web/doc permission flags in the UI or user-creation command. The coding specialist uses smolagents CodeAgent with OpenRouter; authorized web search uses the app's SearXNG service, and Python actions run in smolagents' DockerExecutor. Code-agent tasks require approval and Python artifacts can be downloaded from chat. See [Python Code Agent and Testing](docs/python_code_testing.md) for Docker setup requirements.

   To upload a document, sign in with an account that has the matching `--upload-common` or `--upload-private` permission. Choose **Common** to assign visibility groups to the document (include `demo-readers` for this example), or **Private** to restrict it to the uploader. Upload flags grant upload access only. Rego separately authorizes document reads and deletes for users in the document's visibility groups and for its uploader. A user's `--groups` are separate: users see a common document only when one of their groups intersects that document's visibility groups. Thus both demo accounts can see a common document tagged `demo-readers`, regardless of whether they have `--upload-private`. Document search in chat additionally requires the `document-search-enabled` policy group. The limited account above can search and upload common documents, but cannot use web search or upload private documents. Re-running a command for an existing email updates its password, groups, and upload permissions.
   *(If needed, you can manually re-run schema initialization with `docker compose --env-file server/config/secrets.env -f docker/docker-compose.yml exec server python DB_initialization.py`.)*

3. **Access the platform**:
   | Service | Default Endpoint | Description |
   | :--- | :--- | :--- |
   | **Web Application** | `http://localhost:5173` | Main React user interface |
   | **API Gateway** | `http://localhost:8080` | Application API and health check at `/healthcheck` |
   | **Microservice API Docs** | `http://localhost:8001/docs` | Interactive API documentation (also available on the other FastAPI service ports) |
   | **Temporal Web UI** | `http://localhost:8233` | Durable workflow & ingestion job monitor (gRPC on `7233`) |
   | **Neo4j Browser** | `http://localhost:7474` | Knowledge Graph exploration UI (Bolt on `7687`) |
   | **SeaweedFS S3 API** | `http://localhost:8333` | S3-compatible document object storage |
   | **Grafana Dashboards** | `http://localhost:3000` | Microservices, Runtime & Token Usage telemetry *(requires `--profile observability`)* |

4. **Smoke-test the running application**:
   - Check that the `server` and `chat-service` containers are `Up`, and that databases with health checks show `healthy`:
     ```bash
     docker compose --env-file server/config/secrets.env -f docker/docker-compose.yml ps
     ```
     If you added `OPENROUTER_API_KEY` after starting the stack, restart the application services so they receive it:
     ```bash
     docker compose --env-file server/config/secrets.env -f docker/docker-compose.yml up -d server chat-service rag-service
     ```
   - Check the API Gateway health endpoint. A successful response is HTTP 200 with `HEALTHCHECK STATUS: EVERYTHING OK!`:
     ```powershell
     Invoke-RestMethod http://localhost:8080/healthcheck
     ```
   - Open `http://localhost:5173`, sign in with the account created above, start a conversation, and send a prompt. Chat responses require a working model-provider API key in `server/config/secrets.env`.
   - Optionally upload a small document in the UI and wait for ingestion to finish before asking a question about it.

   If a container is not running or a request fails, inspect its logs:
   ```bash
   docker compose --env-file server/config/secrets.env -f docker/docker-compose.yml logs --tail 100 server chat-service auth-service rag-service
   ```

---

### Option B: Local Development Mode

For rapid iteration on backend services or the React UI:

1. **Start backing infrastructure** (PostgreSQL, Neo4j, SeaweedFS S3, Redis, Temporal, and Observability) via Docker:
   ```bash
   docker compose --env-file server/config/secrets.env -f docker/docker-compose.yml up -d --no-deps postgres neo4j seaweedfs redis temporal otel-collector prometheus loki tempo grafana
   ```
   *(Use `--no-deps` so Docker Compose does not attempt to build/start the containerized backend microservices. Omit `otel-collector prometheus loki tempo grafana` if you do not need local observability dashboards.)*

2. **Initialize the PostgreSQL database and create a user** *(first-time setup)*:
   ```bash
   cd server
   # Demo account: policy grants search access by group; these flags grant uploads
   uv run python -m scripts.create_user --email demo-full@gmail.com --name "Demo Full Access" --groups demo-readers --upload-common --upload-private

   # Limited: document search for demo-readers and common uploads; no web search
   # or private uploads
   uv run python -m scripts.create_user --email demo-limited@gmail.com --name "Demo Limited" --groups document-search-enabled,demo-readers --upload-common
   cd ..
   ```
   Each command prompts for a password. There are no default login credentials. Tool permissions come from the Rego group rules described in Option A, while uploads require the corresponding common/private flag. Upload flags do not grant read or delete access: the Rego policy grants those to users in the document's visibility groups and to its uploader. For example, a common document tagged `demo-readers` is visible to either demo account because both belong to that group. Run a command again with the same email to change its password, groups, or upload permissions.

3. **Start the Application Services (Backend & Frontend)**:
   - **On Windows**, run the included multi-service launcher from the repository root (starts `server`, `chat-service`, `auth-service`, `rag-service`, `md-maker`, `md-ingestor`, `temporal-worker`, and `frontend` in separate windows):
      ```powershell
      .\start-dev.ps1
      ```
      The launcher starts/recreates the OPA and SearXNG containers and configures local backend processes to use them. This also creates the internal SearXNG network used by the DockerExecutor. *(Optional flags: `-Theme <name>`, `-Device <cpu|cuda>`, or `-Services <list>` to start a subset of services.)*

   - **On Linux / macOS** (or manual startup), first start OPA and SearXNG with `docker compose -f docker/docker-compose.yml up -d opa searxng`, then start each backend service from `server/` in separate terminals (ensure `server/config/system.yaml` points to `localhost` and `OPA_URL` points to `http://127.0.0.1:8181/v1/data/askme/rbac/allow`):
      ```bash
      cd server
      export OPA_URL=http://127.0.0.1:8181/v1/data/askme/rbac/allow
      ENV_FLAG=prod uv run --locked python app.py                                                                # Gateway (port 8080)
     ENV_FLAG=prod AUTH_SERVICE_PORT=8003 uv run --locked python -m src.features.authentication.app             # Auth service (port 8003)
     ENV_FLAG=prod uv run --locked python -m src.features.rag.chat.app                                        # Chat service (port 8001)
     ENV_FLAG=prod uv run --locked python -m src.features.rag.knowledge.api.app                              # Retrieval service (port 8002)
     ENV_FLAG=prod uv run --locked uvicorn src.features.md_maker.app:app --host 0.0.0.0 --port 8005             # MD Maker (port 8005)
     ENV_FLAG=prod uv run --locked uvicorn src.features.md_ingestor.app:app --host 0.0.0.0 --port 8006          # MD Ingestor (port 8006)
     ENV_FLAG=prod TEMPORAL_ENABLED=true uv run --locked python -m src.features.temporal.worker                 # Temporal worker
     ```
     Then start the frontend dev server in another terminal:
     ```bash
     cd client
     yarn dev --host 0.0.0.0
     ```

4. **Access the local platform**:
   Open `http://localhost:5173` in your browser (API Gateway Swagger UI is available at `http://localhost:8080/docs`).

---

## Running Tests

The backend includes a comprehensive **Pytest** suite covering microservice orchestration, guardrails, PII redaction, retriever filters, chat specialists, smolagents CodeAgent approvals, PostgreSQL repositories, and telemetry:

```powershell
cd server
$env:PYTHONPATH = ".;src"
uv run python -m pytest -v
```

On Linux or macOS:

```bash
cd server
PYTHONPATH=.:src uv run python -m pytest -v
```

---

## Codebase Map

For a folder-by-folder and file-by-file implementation guide, including chat,
upload, ingestion, retrieval, and authentication call flows, see
[Codebase Structure and Function-Calling Flow](docs/codebase_structure.md).

---

## Detailed Documentation

The README is the high-level system tour. These focused documents add implementation details, contracts, operational steps, or production recommendations beyond the summaries above:

- **[Documentation Hub](docs/README.md)** — Index of the deep dives and technology stack.
- **[Codebase Structure & Function-Calling Flow](docs/codebase_structure.md)** — Folder/file responsibilities, package boundaries, key entry points, and major end-to-end call paths.
- **[System & Microservices Architecture](docs/system_architecture.md)** — Module-level service responsibilities, shared connectors, configuration ownership, and architectural topology.
- **[Multi-Agent Orchestration & Workflows](docs/multi_agent_and_workflows.md)** — Specialist selection/dependencies, per-agent configuration, progress events, approval gates, and sandbox isolation.
- **[Google Workspace Integration](docs/google_workspace_integration.md)** — OAuth setup, deployment configuration, encrypted account isolation, all upstream Workspace tools, and chat approval controls.
- **[Local filesystem access](docs/local_filesystem.md)** — Pydantic AI Harness tools, the isolated filesystem service, Windows companion setup, user path grants, and approval-gated changes without shell access.
- **[Implementing ReAct in the Chat Orchestrator](docs/react_implementation_plan.md)** — Why the chat pipeline is currently plan-execute only, and how to add a PydanticAI ReAct loop with budgets, safety controls and tests.
- **[Vector RAG & Document Ingestion Pipeline](docs/hybrid_rag_and_ingestion.md)** — Conversion, multimodal enrichment, chunk metadata/provenance, indexing, access filtering, and retrieval stages.
- **[API Reference & Real-Time Streaming](docs/api_and_realtime_spec.md)** — Request/response contracts, authentication modes, route details, Socket.IO payloads, and internal service envelopes.
- **[Security, Privacy & Guardrails](docs/security_privacy_guardrails.md)** — PII handling boundaries, guardrail behavior, OPA policy actions, document isolation, and secret governance.
- **[Frontend & White-Label Architecture](docs/frontend_and_whitelabel.md)** — Provider/component structure, route and API modules, localization files, and tenant-specific bundle process.
- **[Deployment, Observability & Testing](docs/deployment_observability_testing.md)** — Compose operations, worker configuration, observability dashboards, test commands, evaluation endpoints, and evaluation dependencies.
- **[Production Deployment Guide](docs/production_deployment.md)** — Deploy Docker images to GKE, EKS, or AKS with Helm, configure managed dependencies, and review production operations.
- **[Architecture & Scalability Recommendations](docs/scalability_and_architecture.md)** — Current deployment constraints, replica-safe target architecture, production packaging, and phased work required before production reliability.
