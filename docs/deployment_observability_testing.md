# Deployment, Observability & Testing Guide

This guide covers the local multi-container Docker Compose stack, database bootstrap and migration status, Temporal worker operations, the observability stack, and the automated Pytest suite.

---

## 1. Docker Compose Deployment (`docker/`)

The `docker/docker-compose.yml` file orchestrates the local and single-host development stack. Several backend roles reuse the shared backend image:

| Container / Dockerfile | Role |
| :--- | :--- |
| `docker/client/Dockerfile` | Multi-stage Node/Vite build served by Nginx (`client/nginx.conf`). |
| `docker/server/Dockerfile` | Flask/Socket.IO API Gateway (`server/app.py`) when built as a separate image. |
| `docker/chat/Dockerfile` | Chat & Multi-Agent Orchestration microservice (`server/src/features/rag/chat/`). |
| `docker/rag/Dockerfile` | Knowledge-retrieval microservice (`server/src/features/rag/knowledge/`). |
| `docker/services/Dockerfile` | Ingestion (`md_maker`, `md_ingestor`), Authentication, and Temporal workers. |
| **Infrastructure Services** | PostgreSQL, Neo4j, S3-compatible Object Storage, Redis, Temporal Server, SearXNG web search, and the optional Observability Stack. |

### Deployment Steps
1. Copy `server/config/secrets.env.example` to `server/config/secrets.env`. This is the shared environment file for Docker Compose and local application runs.
2. Build and start the stack:
   ```bash
   docker compose --env-file server/config/secrets.env -f docker/docker-compose.yml up -d --build
   ```
3. Initialize the PostgreSQL schema using `docker/server/DB_initialization.py`:
   ```bash
   docker compose --env-file server/config/secrets.env -f docker/docker-compose.yml exec server python /app/DB_initialization.py
   ```
4. Provision an initial administrator user:
   ```bash
   docker compose --env-file server/config/secrets.env -f docker/docker-compose.yml exec -it server python -m scripts.create_user --email you@example.com --name "Your Name"
   ```

### Rebuild after changes

From the repository root, rebuild and restart the stack after changing client or backend code:
```bash
docker compose --env-file server/config/secrets.env -f docker/docker-compose.yml up -d --build
```
This rebuilds the local client and shared backend images. SearXNG uses an upstream image; changes to `docker/searxng/settings.yml` are mounted into its container. Restart SearXNG after editing that file so it reloads the configuration:
```bash
docker compose --env-file server/config/secrets.env -f docker/docker-compose.yml restart searxng
```
To refresh the SearXNG image too, pull it first:
```bash
docker compose --env-file server/config/secrets.env -f docker/docker-compose.yml pull searxng
docker compose --env-file server/config/secrets.env -f docker/docker-compose.yml up -d --build
```

---

## 2. Temporal Durable Workers (`server/src/features/temporal/`)

Temporal currently orchestrates the document-processing workflows independently of the synchronous service implementation:
- **Worker Process (`src/features/temporal/worker.py`)**: Polls the microservices task queue and registers document extraction, ingestion, and deletion activities. It also registers the workflow definitions in `workflows.py`.
- **Client Integration (`src/features/temporal/client.py`)**: Used by the document-ingestion API paths to start ingestion, extraction, and deletion workflows and wait for their results.
- **Evaluation caveat**: `EvaluationWorkflow` is among the registered workflow definitions, but `run_evaluation_activity` is not in this worker's activity list. The workflow therefore cannot currently complete on this worker. The evaluation REST service instead uses its own FastAPI background tasks for asynchronous requests.
- **Configuration Validation**: Verified by `server/tests/test_temporal_config.py`.

---

## 4. Full-Stack Observability (`docker/observability/`)

Observability is split between Prometheus scraping and the Flask gateway's optional OpenTelemetry export. The Authentication, Chat, RAG, MD Maker, and MD Ingestor FastAPI services use `configure_fastapi_metrics` in `server/src/shared/telemetry.py` to expose request/process metrics at `/metrics`; they are not configured there to export OTLP logs or traces. The Evaluation FastAPI service is not currently instrumented or included in the Prometheus scrape configuration. When `OTEL_ENABLED=true`, the Flask gateway exposes its Prometheus metrics endpoint and exports traces and logs from the `ask.telemetry` logger to the OpenTelemetry Collector. Prometheus scrapes the configured application `/metrics` endpoints directly and also scrapes the Collector's Prometheus exporter:

Enable the Compose `observability` profile when `OTEL_ENABLED=true`. If the profile is off (as recommended with the low-memory override), set `OTEL_ENABLED=false` to avoid retry messages from exporters targeting an unavailable collector.

```mermaid
flowchart LR
    Gateway["Flask Gateway<br/>OTLP traces + logs"] -->|OTLP gRPC| OTel["OpenTelemetry Collector<br/>(otel-collector.yml)"]
    Apps["Gateway + FastAPI services<br/>/metrics"] -->|Scrape every 15s| Prom["Prometheus<br/>(prometheus.yml)"]
    OTel -->|"Prometheus exporter :8889"| Prom
    OTel -->|Logs| Loki["Loki<br/>(loki.yml)"]
    OTel -->|Traces| Tempo["Tempo<br/>(tempo.yml)"]
    Prom & Loki & Tempo --> Grafana["Grafana<br/>(Provisioned Dashboards)"]
```

### Pre-Provisioned Grafana Dashboards (`docker/observability/grafana/dashboards/`)
1. **`ask-overview.json` — Application Overview**:
   - Chat request and error rates, LLM token totals and rates, chat and RAG latency, HTTP traffic and p95 latency by service, 5xx errors, healthy scrape targets, and application logs.
2. **`ask-microservices.json` — Microservices Health & Latency**:
   - Request throughput (RPS), HTTP status distributions, p50/p95/p99 latencies across Gateway, Auth, Chat, RAG, MD Maker, and MD Ingestor.
3. **`ask-runtime.json` — Runtime & Agent Execution**:
   - Distributed trace waterfalls from Tempo showing time spent in Guardrails, vector retrieval, reranking, and the chat agent/CodeAgent.
4. **`ask-token-usage.json` — LLM Token & Cost Analytics**:
   - Prompt vs. completion token rates and estimated costs, filterable by model, user, and label in the PostgreSQL token-usage data.

To start the application with observability, set `OTEL_ENABLED=true` in `server/config/secrets.env` and run this from the repository root:

```bash
docker compose --env-file server/config/secrets.env -f docker/docker-compose.yml --profile observability up -d --build
```

If using the low-memory override, add `-f docker/docker-compose.lowmem.yml` before `--profile observability`. Keep `OTEL_ENABLED=false` when the profile is off to avoid exporter retries. The configured FastAPI services expose `/metrics` for Prometheus scraping, and the Flask gateway does so when `OTEL_ENABLED=true`. The gateway's chat/token metrics are also exposed for Prometheus scraping; its OTLP export sends logs and traces through the Collector.

Dashboards are provisioned automatically by Grafana from this directory. Open `http://localhost:${GRAFANA_PORT:-3000}` and select **AskMe Overview** in the **AskMe** folder. Local default credentials are `demo` / `demo`; deployments can override them with `GRAFANA_ADMIN_USER` and `GRAFANA_ADMIN_PASSWORD`.

---

## 5. Automated Testing Suite (`server/tests/`)

The backend includes a comprehensive **Pytest** suite validating core infrastructure, safety guardrails, retrieval filters, and service contracts:

| Test File | Verification Scope |
| :--- | :--- |
| `test_service_layout.py` | Enforces standardized microservice directory and module conventions. |
| `test_microservices_orchestration.py` | Validates inter-service communication envelopes and orchestration flows. |
| `test_settings.py` | Verifies YAML configuration loading and Pydantic validation in `config/settings.py`. |
| `test_agent_skills.py` | Validates skill discovery/frontmatter, prompt rendering, routing examples/actions, and settings prompt resolution. |
| `test_authentication_hashing.py` | Tests password hashing, salting, and credential verification. |
| `test_pii_redactor.py` | Validates PII detection and redaction masks across diverse text inputs. |
| `test_nemo_guardrails.py` | Tests input/output guardrail enforcement, prompt-injection detection, and policy blocking. |
| `test_opa_rbac.py` | Validates the remote OPA request/response contract and fail-closed behavior. |
| `test_opa_knowledge_permissions.py`, `tests/opa/rbac_test.rego` | Validates knowledge-service OPA action routing, Helm policy synchronization, and Rego authorization rules. |
| `test_knowledge_provenance.py` | Verifies UUIDv7 `KnowledgeSourceID` generation and end-to-end provenance tracking. |
| `test_pydantic_ai_and_hitl.py` | Tests `pydantic_ai` model/message adapters and HITL approval gates on write tools. |
| `test_google_workspace.py` | Tests per-user preference isolation, encrypted Google credential storage, chat opt-in parsing, and fail-closed Workspace tool approval classification. |
| `test_retriever_filters.py` | Verifies metadata and RBAC filter compilation for Vector and Graph RAG. |
| `test_orchestrator.py` | Tests intent routing, specialists, upload extraction, final-answer streaming, and approval-gated code execution. |
| `test_python_code_tools.py` | Tests smolagents Docker configuration, SearXNG tool serialization, artifact normalization, OpenRouter setup, workspace bounds, and approval handling. |
| `test_huggingface_tokenizer.py` | Validates local/HuggingFace tokenizer loading and token counting accuracy. |
| `test_postgres_repositories.py` | Integration tests for PostgreSQL chat, user, token, and per-message feedback repositories. |
| `test_temporal_config.py` | Validates Temporal client, task queue, and worker configuration. |
| `test_telemetry.py` & `test_fastapi_metrics.py` | Verifies OpenTelemetry span emission and Prometheus `/metrics` endpoints. |
| `test_evaluation_pipeline.py` | Tests the full LLM evaluation pipeline: Ragas metrics, NeMo Evaluator client, benchmark runner, regression detection, storage, and FastAPI evaluation endpoints. |

### Running the Test Suite

PowerShell:

```powershell
cd server
$env:PYTHONPATH = ".;src"
uv run python -m pytest -v
```

Linux/macOS:

```bash
cd server
PYTHONPATH=.:src uv run python -m pytest -v
```

---

## 6. LLM Evaluation Pipeline

AskMe includes an evaluation and benchmarking pipeline that can be triggered on demand through the evaluation REST API. An `EvaluationWorkflow` definition and activity implementation exist, but the current Temporal worker does not register that activity, so the workflow is not currently runnable on that worker. The evaluation REST API's asynchronous mode uses process-local FastAPI `BackgroundTasks`. No nightly Temporal schedule is automatically registered.

### Architecture

```
Evaluation REST request
        │
        ▼
Evaluation FastAPI service
        │
        ▼
BenchmarkRunner ──┬── RagasEvaluator
                  └── NemoEvaluatorClient ── REST → NeMo Evaluator
        │
        ▼
Individual EvalRunResult records → JSON files (default) or PostgreSQL
```

The Temporal workflow definition points to the same benchmark runner through `run_evaluation_activity`; to enable this path, register that activity with a worker. Temporal schedules must also be provisioned separately if recurring evaluation is required.

### Components

| Module | Description |
|:---|:---|
| `src/features/evaluation/schemas.py` | Pydantic types: `EvalSample`, `EvalRunResult`, `BenchmarkReport`. |
| `src/features/evaluation/ragas_evaluator.py` | Wraps Ragas 0.3 `evaluate()` with `SingleTurnSample` API. |
| `src/features/evaluation/nemo_evaluator.py` | Async REST client for the NeMo Evaluator microservice. |
| `src/features/evaluation/benchmark_runner.py` | Orchestrates both backends concurrently; regression detection. |
| `src/features/evaluation/dataset_loader.py` | Loads YAML golden-question datasets from `config/evaluation/datasets/`. |
| `src/features/evaluation/storage.py` | `JsonEvalStorage` (default) and `PostgresEvalStorage`. |
| `src/features/evaluation/app.py` | FastAPI microservice exposing eval endpoints. |
| `src/features/temporal/workflows.py` | `EvaluationWorkflow`, which can be started by a Temporal client or an externally configured schedule. |
| `src/features/temporal/activities.py` | Implements `run_evaluation_activity`; it is not currently registered by `src/features/temporal/worker.py`. |

### Configuration

Edit `config/evaluation.yaml` to declare:
- Which Ragas metrics are computed.
- NeMo Evaluator URL and benchmark list.
- Storage backend (`json` or `postgres`).
- Regression threshold for comparing completed runs. No evaluation cron/schedule is configured here; create and wire a Temporal schedule separately if recurring execution is required.

### Evaluation REST API

| Method | Path | Description |
|:---|:---|:---|
| `GET` | `/evaluate/health` | Liveness check. |
| `POST` | `/evaluate/ragas` | Trigger Ragas evaluation. With `async_run=false`, this runs Ragas only; the asynchronous branch currently dispatches the combined runner. |
| `POST` | `/evaluate/nemo` | Trigger NeMo benchmarks. With `async_run=false`, this runs NeMo only; the asynchronous branch currently dispatches the combined runner. |
| `POST` | `/evaluate/run` | Full benchmark (Ragas + NeMo concurrently). |
| `GET` | `/evaluate/results` | List runs (filterable by `backend`, `status`). |
| `GET` | `/evaluate/results/{run_id}` | Full detail for a single run. |

### Dependency Notes

Ragas 0.3.x requires `tenacity<9.0.0`. The `pyproject.toml` pins were relaxed to `tenacity>=8.1.0,<9.0.0` and `requests>=2.32.3` to satisfy this. All other packages continue to function at their resolved versions.

NeMo Evaluator is a **microservice** (not a pip package). Point `NEMO_EVALUATOR_URL` to a running NVIDIA NeMo Evaluator instance. When the service is unreachable, the client returns a `FAILED` result; the combined runner can still return the Ragas result. Async evaluation uses FastAPI background tasks, so an evaluation may be interrupted if that API process restarts. Results are saved per backend run; the combined `report_id` is not itself an individual stored run ID.
