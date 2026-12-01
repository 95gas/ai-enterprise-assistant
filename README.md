# `ai-enterprise-assistant`

**Enterprise Multi-Agent Hybrid RAG & Conversational AI Platform**

`ai-enterprise-assistant` is a full-stack, microservices-based Retrieval-Augmented Generation (RAG) and agentic AI system built for regulated enterprise environments. It combines **Hybrid Retrieval** (dense vector search + Neo4j Knowledge Graph traversal + reranking), an orchestrator with focused chat specialists, **multimodal document ingestion**, **NVIDIA NeMo Guardrails & PII redaction**, **durable Temporal workflows**, and a **white-label React/TypeScript web application**.

---

## Key Features

- **Multi-Agent Chat Orchestration**: Routes requests to web research, authorized document retrieval, uploaded-file reading, Markdown creation, and code-generation specialists, followed by a dedicated answer synthesizer that streams the user-facing response.
- **Chat File Analysis**: Attach up to five PDF, TXT, CSV, XLS/XLSX, PNG, JPG/JPEG, WEBP, or BMP files for extraction and summarization (10 MB each, 20 MB total, up to 20 PDF pages).
- **Hybrid Vector + Graph RAG**: Fuses semantic vector similarity (`VectorRAG`) with multi-hop Neo4j Knowledge Graph traversal (`GraphRAG`), pre-retrieval RBAC/metadata filtering, and cross-encoder/LLM reranking.
- **Two-Stage Multimodal Ingestion (`md_maker` + `md_ingestor`)**: Parses PDFs, Office suites (`.docx`, `.pptx`, `.xlsx`), and SharePoint repositories into structured Markdown enriched with VLM/LLM image, slide, and table descriptions before indexing into Vector and Graph stores.
- **Durable Workflow Execution**: Powered by **Temporal** to handle long-running ingestion pipelines, SharePoint syncs, and deep multi-agent research without HTTP timeouts or state loss.
- **Enterprise Security, Privacy & Guardrails**: Supports LDAP/Active Directory and local JWT authentication, automated PII redaction (`pii_redactor`), programmable **NVIDIA NeMo Guardrails**, and document-level RBAC isolation.
- **White-Label & Localized Web Client**: React + TypeScript + Tailwind/Shadcn SPA featuring live agent trace inspection, built-in PDF viewing, token usage forecasting, multi-language support (`en`, `it`, `zh` via Lingui), and white-label tenant builds (`default`, `askme`, `askme`, `necto`).
- **Full-Stack Observability**: End-to-end OpenTelemetry instrumentation feeding Prometheus, Loki, Tempo, and pre-provisioned Grafana dashboards.

---

## Architecture at a Glance

```mermaid
flowchart TB
    Client["React + TypeScript SPA<br/>(client/)"] --> Gateway["FastAPI Gateway & WebSockets<br/>(server/app.py)"]
    Gateway --> Guardrails["PII Redactor & NeMo Guardrails"]

    Guardrails --> Auth["Authentication Service<br/>(LDAP / DB / JWT)"]
    Guardrails --> Chat["Chat & Multi-Agent Service<br/>(7 Agents / Workflows / MCP)"]
    Guardrails --> MDMaker["MD Maker Service<br/>(PDF / Office / VLM Parser)"]

    Chat <--> RAG["Hybrid RAG Service<br/>(VectorRAG + GraphRAG + Reranker)"]
    Chat <--> Temporal["Temporal Durable Workers"]
    MDMaker --> MDIngest["MD Ingestor Service<br/>(Chunker / Embedder / Indexer)"]
    Temporal --> MDMaker
    Temporal --> MDIngest

    Auth & Chat --> PG[("PostgreSQL")]
    RAG & MDIngest --> Vec[("Vector Store")]
    RAG & MDIngest --> Neo4j[("Neo4j Graph")]
    MDMaker & MDIngest --> S3[("S3 Storage & SharePoint")]
```

---

## Repository Structure

```text
ai-enterprise-assistant/
├── client/                     # React + TypeScript + Vite SPA frontend
│   ├── config/                 # White-label tenant configurations (default, askme, askme, necto)
│   └── src/                    # Components, API clients, Lingui locales (en/it/zh), routes
├── docker/                     # Dockerfiles, docker-compose.yml & observability stack
│   └── observability/          # OpenTelemetry Collector, Prometheus, Loki, Tempo, Grafana
├── docs/                       # Detailed architecture, API, RAG, security & ops documentation
├── server/                     # Python 3.10+ FastAPI backend & microservices
│   ├── api/                    # Public Gateway routers (/login, /conversation, /ingest)
│   ├── config/                 # YAML service configs, prompts, guardrails & secrets templates
│   ├── scripts/                # Admin utilities (create_user.py, ES-to-Postgres migration)
│   ├── src/
│   │   ├── common/             # Shared DB/S3/SharePoint connectors, LLM managers, privacy, telemetry
│   │   ├── knowledge/          # Vector and Graph knowledge abstractions
│   │   └── services/           # Microservices: authentication, chat, md_ingestor, md_maker, rag, temporal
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
for chat and `qwen/qwen3-embedding-8b` for embeddings. The backend
selects the first entry under `chat_models` in `server/config/models.yaml`; it
cannot be overridden in the client. Set a free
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
- **LLM & VLM Provider Keys**: API keys and base URLs for OpenRouter (including the configured chat and embedding models), OpenAI, Azure OpenAI, or self-hosted vLLM/Ollama endpoints (`OLLAMA_BASE_URL`).
- **Relational & Graph Databases**: PostgreSQL connection credentials (`POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`) and Neo4j credentials (`NEO4J_USERNAME`, `NEO4J_PASSWORD`, `NEO4J_DATABASE`). For the local Neo4j Community container, use the default database name `neo4j`, the required admin username `neo4j`, and a password of at least 8 characters. If the Neo4j data volume has already been initialized, configure the credentials already stored in that database; changing `NEO4J_AUTH` does not reset them.
- **Object Storage & SharePoint**: SeaweedFS / S3 credentials (`S3_ACCESS_KEY`, `S3_SECRET_KEY`) and optional Microsoft SharePoint / Graph API credentials (`SHAREPOINT_TENANT_ID`, `SHAREPOINT_CLIENT_ID`, `SHAREPOINT_CLIENT_SECRET`, `SHAREPOINT_SITE_URL`).
- **Authentication & LDAP**: `JWT_SECRET`, token expiration TTL, and optional enterprise LDAP bind settings (`LDAP_SERVER_URI`, `LDAP_BIND_DN`, `LDAP_BIND_PASSWORD`, `LDAP_BASE_DN`).
- **Temporal & Observability**: Temporal server address/namespace (`TEMPORAL_ADDRESS`, `TEMPORAL_NAMESPACE`) and OpenTelemetry toggles (`OTEL_ENABLED`, `OTEL_EXPORTER_OTLP_ENDPOINT`).

### 2. Backend Service Configurations (`server/config/`)
Backend settings live in `server/config/`. Core settings are validated by
`server/config/settings.py`; evaluation, S3, and NeMo Guardrails load their
configuration directly:

| Configuration File | What You Can Configure |
| :--- | :--- |
| **`system.yaml`** | Theme, HTTP port, worker count, device, and allowed origins. |
| **`chat.yaml`** | Chat history size, web-search page limit, attachment limits, and intent-model settings. |
| **`models.yaml`** | Model providers and the configured chat, embedding, helper, document, and vision models. |
| **`ingestion.yaml`** | Chunking, date formatting, and private-document limits. |
| **`users.yaml`** | Default account limits, group mappings, and permission rules. |
| **`microservices.yaml`** | Shared task time-to-live. |
| **`evaluation.yaml`** | Evaluation model, enabled evaluators, metrics, datasets, and result storage. |
| **`storage.yaml`** | Shared S3 folder structure. |
| **`guardrails/config.yml`, `guardrails/prompts.yml`** | NeMo Guardrails input/output rails and their prompts. |
| **`prompts/`** | Markdown prompt templates loaded by `PromptManager`; this is not a YAML settings file. |

### 3. Frontend & White-Label Configuration (`client/config/`)
The React client supports multi-tenant white-labeling via profile folders under `client/config/` (`default`, `askme`, `askme`, `necto`):
- **`client/config/<tenant>/.env`**: Configure `VITE_API_BASE_URL`, WebSocket endpoint, default UI language (`en`, `it`, `zh`), and tenant display metadata.
- **`client/config/<tenant>/src/index.css`**: Customize CSS color tokens, typography, and brand theme variables.
- **`client/config/<tenant>/public/{logo.svg,icon.svg}`**: Replace brand logos and browser favicons.
- **`client/config/<tenant>/nginx.conf`**: Customize reverse-proxy routes, caching headers, and SPA fallback rules for production builds.

---

## How to Run

### Minimum Hardware

For the full Docker Compose stack using hosted model APIs:

| Resource | Practical minimum |
| :--- | :--- |
| CPU | 4 64-bit CPU cores |
| RAM | 16 GB system RAM; allocate about 12 GB to Docker and use `docker-compose.lowmem.yml` |
| Free disk | 50 GB for Docker images, build cache, and application data; allow more for uploaded documents |
| GPU | Not required when using hosted model APIs |
| Software | 64-bit Windows, macOS, or Linux with Docker Engine/Desktop and Docker Compose v2 |

These are recommended minimums for a local development deployment, not production sizing guarantees. Keep the optional observability profile disabled on a 16 GB machine. Running models locally through Ollama or vLLM requires additional memory and, depending on the model, a compatible GPU; size that hardware for the selected model.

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

   # Limited: can search documents visible to demo-readers, but not the web or upload
   docker compose --env-file server/config/secrets.env -f docker/docker-compose.yml -f docker/docker-compose.lowmem.yml exec -it server python -m scripts.create_user --email demo-limited@gmail.com --name "Demo Limited" --groups document-search-enabled,demo-readers
   ```
   Each command prompts for a password. Sign in with the corresponding email and password you entered. Tool access is granted by the configured OPA policy: `demo-full-access` grants both web and document search, `web-search-enabled` grants web search, and `document-search-enabled` grants document search. The local fallback policy is implemented in `server/src/services/authentication/opa.py`; `server/config/opa/rbac.rego` is the policy source for a separately deployed OPA server. The `demo-full@gmail.com` entry in `server/config/users.yaml` adds the full-access group automatically when that account signs in. Assign these groups through the user's group configuration; there are no web/doc permission flags in the UI or user-creation command. Markdown creation and code generation are available to authenticated users; code execution still requires the user's approval.

   To upload a document, sign in as `demo-full@gmail.com`, open **Documents**, and upload a supported file. Choose **Common** to share it with selected visibility groups (for this example, include `demo-readers`), or **Private** to restrict it to the uploader. The account must have the matching `--upload-common` or `--upload-private` permission. Document search also requires policy authorization and only returns documents whose visibility groups the user belongs to. The limited account above can search the shared demo documents but cannot upload documents or use web search. Re-running a command for an existing email updates its upload permissions and password.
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

   # Limited: document search for demo-readers; no web search or uploads
   uv run python -m scripts.create_user --email demo-limited@gmail.com --name "Demo Limited" --groups document-search-enabled,demo-readers
   cd ..
   ```
   Each command prompts for a password. There are no default login credentials. Tool permissions come from the Rego group rules described in Option A, while uploads require the corresponding common/private flag. Run a command again with the same email to change its password or upload permissions.

3. **Start the Application Services (Backend & Frontend)**:
   - **On Windows**, run the included multi-service launcher from the repository root (starts `server`, `chat-service`, `auth-service`, `rag-service`, `md-maker`, `md-ingestor`, `temporal-worker`, and `frontend` in separate windows):
     ```powershell
     .\start-dev.ps1
     ```
     *(Optional flags: `-Theme <name>`, `-Device <cpu|cuda>`, or `-Services <list>` to start a subset of services.)*

   - **On Linux / macOS** (or manual startup), start each backend service from `server/` in separate terminals (ensure `server/config/system.yaml` and `server/config/microservices.yaml` point to `localhost`):
     ```bash
     cd server
     ENV_FLAG=prod uv run --locked python app.py                                                                # Gateway (port 8080)
     ENV_FLAG=prod AUTH_SERVICE_PORT=8003 uv run --locked python -m src.services.authentication.app             # Auth service (port 8003)
     ENV_FLAG=prod uv run --locked python -m src.services.chat.app                                              # Chat service (port 8001)
     ENV_FLAG=prod uv run --locked python -m src.services.rag.app                                               # RAG service (port 8002)
     ENV_FLAG=prod uv run --locked uvicorn src.services.md_maker.app:app --host 0.0.0.0 --port 8005             # MD Maker (port 8005)
     ENV_FLAG=prod uv run --locked uvicorn src.services.md_ingestor.app:app --host 0.0.0.0 --port 8006          # MD Ingestor (port 8006)
     ENV_FLAG=prod TEMPORAL_ENABLED=true uv run --locked python -m src.services.temporal.worker                 # Temporal worker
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

The backend includes a comprehensive **Pytest** suite covering microservice orchestration, guardrails, PII redaction, retriever filters, chat specialists, code-sandbox approvals, PostgreSQL repositories, and telemetry:

```bash
cd server
uv run pytest -v
```

---

## Detailed Documentation

For deep dives into system internals, API contracts, and operational runbooks, explore the [`docs/`](docs/README.md) directory:

- **[Documentation Hub](docs/README.md)** — Master index and technology matrix.
- **[System & Microservices Architecture](docs/system_architecture.md)** — Service boundaries, shared libraries, and polyglot storage.
- **[Multi-Agent Orchestration & Workflows](docs/multi_agent_and_workflows.md)** — intent routing, chat specialists, upload limits, citations, and safe code-execution approvals.
- **[Hybrid RAG & Document Ingestion Pipeline](docs/hybrid_rag_and_ingestion.md)** — `md_maker`, `md_ingestor`, multimodal enrichment, `VectorRAG`, `GraphRAG`, and reranking.
- **[API Reference & Real-Time Streaming](docs/api_and_realtime_spec.md)** — Gateway REST endpoints and WebSocket event schemas.
- **[Security, Privacy & Guardrails](docs/security_privacy_guardrails.md)** — LDAP/JWT auth, PII redaction, NeMo Guardrails, and document-level RBAC.
- **[Frontend & White-Label Architecture](docs/frontend_and_whitelabel.md)** — React SPA architecture, Lingui i18n, and multi-tenant branding.
- **[Deployment, Observability & Testing](docs/deployment_observability_testing.md)** — Production deployment, ES-to-Postgres migration, Grafana dashboards, and Pytest coverage.
