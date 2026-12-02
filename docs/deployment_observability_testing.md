# Deployment, Observability & Testing Guide

This guide covers containerized deployment with Docker Compose, database bootstrap and migration procedures, Temporal worker operations, the OpenTelemetry/Grafana observability stack, and the automated Pytest suite.

---

## 1. Docker Compose Deployment (`docker/`)

The `docker/docker-compose.yml` file orchestrates the complete production/staging topology across dedicated service images:

| Container / Dockerfile | Role |
| :--- | :--- |
| `docker/client/Dockerfile` | Multi-stage Node/Vite build served by Nginx (`client/nginx.conf`). |
| `docker/server/Dockerfile` | Main FastAPI API Gateway (`server/app.py`). |
| `docker/chat/Dockerfile` | Chat & Multi-Agent Orchestration microservice (`services/chat/`). |
| `docker/rag/Dockerfile` | Hybrid Vector + Graph RAG microservice (`services/rag/`). |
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

## 2. Legacy Elasticsearch to PostgreSQL Migration

For deployments upgrading from earlier Elasticsearch-backed versions of the platform, `server/scripts/migrate_elasticsearch_to_postgres.py` provides an automated, idempotent migration utility:
- Extracts historical users, chat sessions, messages, feedback records, and token usage logs from Elasticsearch (`common/connectors/elastic/`).
- Transforms and loads records into the normalized PostgreSQL schema (`common/connectors/postgres/models.py`).
- Verified by `server/tests/test_postgres_migration.py` and `server/tests/test_postgres_repositories.py`.

---

## 3. Temporal Durable Workers (`services/temporal/`)

Temporal decouples long-running ingestion and multi-agent research workflows from synchronous HTTP request lifecycles:
- **Worker Process (`worker.py`)**: Polls task queues and executes deterministic `workflows.py` and I/O `activities.py`.
- **Client Integration (`client.py`)**: Used by `api/ingest.py` and `services/chat/temporal.py` to start workflows, query status, and send cancellation signals.
- **Configuration Validation**: Verified by `server/tests/test_temporal_config.py`.

---

## 4. Full-Stack Observability (`docker/observability/`)

Every FastAPI service and worker is instrumented via `server/src/common/telemetry.py` using OpenTelemetry (`OTLP`), exporting metrics, structured logs, and distributed traces to the observability stack:

Enable the Compose `observability` profile when `OTEL_ENABLED=true`. If the profile is off (as recommended with the low-memory override), set `OTEL_ENABLED=false` to avoid retry messages from exporters targeting an unavailable collector.

```mermaid
flowchart LR
    Services["FastAPI Gateway &<br/>Microservices<br/>(common/telemetry.py)"] -->|OTLP gRPC/HTTP| OTel["OpenTelemetry Collector<br/>(otel-collector.yml)"]
    OTel -->|Metrics| Prom["Prometheus<br/>(prometheus.yml)"]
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
   - Distributed trace waterfalls from Tempo showing time spent in Guardrails, VectorRAG, GraphRAG, reranking, and the chat agent/code runner.
4. **`ask-token-usage.json` — LLM Token & Cost Analytics**:
   - Prompt vs. completion token rates by model, agent, and user/tenant, supporting capacity planning and cost attribution.

To start the application with observability, set `OTEL_ENABLED=true` in `server/config/secrets.env` and run this from the repository root:

```bash
docker compose --env-file server/config/secrets.env -f docker/docker-compose.yml --profile observability up -d --build
```

If using the low-memory override, add `-f docker/docker-compose.lowmem.yml` before `--profile observability`. Keep `OTEL_ENABLED=false` when the profile is off to avoid exporter retries. Standalone services expose `/metrics` for Prometheus scraping; enabling OpenTelemetry additionally sends chat/token metrics, logs, and traces through the collector.

Dashboards are provisioned automatically by Grafana from this directory. Open `http://localhost:${GRAFANA_PORT:-3000}` and select **AskMe Overview** in the **AskMe** folder. Local default credentials are `demo` / `demo`; deployments can override them with `GRAFANA_ADMIN_USER` and `GRAFANA_ADMIN_PASSWORD`.

---

## 5. Automated Testing Suite (`server/tests/`)

The backend includes a comprehensive **Pytest** suite validating core infrastructure, safety guardrails, retrieval filters, and service contracts:

| Test File | Verification Scope |
| :--- | :--- |
| `test_service_layout.py` | Enforces standardized microservice directory and module conventions. |
| `test_microservices_orchestration.py` | Validates inter-service communication envelopes and orchestration flows. |
| `test_settings.py` | Verifies YAML configuration loading and Pydantic validation in `config/settings.py`. |
| `test_authentication_hashing.py` | Tests password hashing, salting, and credential verification. |
| `test_pii_redactor.py` | Validates PII detection and redaction masks across diverse text inputs. |
| `test_nemo_guardrails.py` | Tests input/output guardrail enforcement, prompt-injection detection, and policy blocking. |
| `test_opa_rbac.py` | Validates OPA RBAC policy evaluation, visibility-group isolation, and fail-closed behavior. |
| `test_knowledge_provenance.py` | Verifies UUIDv7 `KnowledgeSourceID` generation and end-to-end provenance tracking. |
| `test_pydantic_ai_and_hitl.py` | Tests `pydantic_ai` model/message adapters and HITL approval gates on write tools. |
| `test_retriever_filters.py` | Verifies metadata and RBAC filter compilation for Vector and Graph RAG. |
| `test_orchestrator.py` | Tests intent routing, specialists, upload extraction, final-answer streaming, and approval-gated code execution. |
| `test_huggingface_tokenizer.py` | Validates local/HuggingFace tokenizer loading and token counting accuracy. |
| `test_postgres_repositories.py` | Integration tests for PostgreSQL chat, user, token, and feedback repositories. |
| `test_postgres_migration.py` | Verifies Elasticsearch-to-PostgreSQL data migration integrity. |
| `test_temporal_config.py` | Validates Temporal client, task queue, and worker configuration. |
| `test_telemetry.py` & `test_fastapi_metrics.py` | Verifies OpenTelemetry span emission and Prometheus `/metrics` endpoints. |
| `test_evaluation_pipeline.py` | Tests the full LLM evaluation pipeline: Ragas metrics, NeMo Evaluator client, benchmark runner, regression detection, storage, and FastAPI evaluation endpoints. |

### Running the Test Suite
```bash
cd server
uv run pytest -v
```

---

## 6. Continuous LLM Evaluation Pipeline

AskMe includes an evaluation and benchmarking pipeline that can be triggered on demand through the evaluation REST API or `EvaluationWorkflow`. The workflow and configuration support scheduled execution, but this repository does not currently register a nightly Temporal schedule automatically.

### Architecture

```
On-demand REST request or Temporal workflow start
        │
        ▼
EvaluationWorkflow (Temporal)
        │
        ├──► run_evaluation_activity
        │         │
        │         ├──► RagasEvaluator       (faithfulness, answer_relevancy,
        │         │       [asyncio.gather]    context_precision, context_recall)
        │         │
        │         └──► NemoEvaluatorClient  (custom_qa, mmlu benchmarks)
        │                   REST → NeMo Evaluator microservice
        │
        └──► BenchmarkReport stored in JsonEvalStorage / PostgresEvalStorage
```

### Components

| Module | Description |
|:---|:---|
| `src/services/evaluation/schemas.py` | Pydantic types: `EvalSample`, `EvalRunResult`, `BenchmarkReport`. |
| `src/services/evaluation/ragas_evaluator.py` | Wraps Ragas 0.3 `evaluate()` with `SingleTurnSample` API. |
| `src/services/evaluation/nemo_evaluator.py` | Async REST client for the NeMo Evaluator microservice. |
| `src/services/evaluation/benchmark_runner.py` | Orchestrates both backends concurrently; regression detection. |
| `src/services/evaluation/dataset_loader.py` | Loads YAML golden-question datasets from `config/evaluation/datasets/`. |
| `src/services/evaluation/storage.py` | `JsonEvalStorage` (default) and `PostgresEvalStorage`. |
| `src/services/evaluation/app.py` | FastAPI microservice exposing eval endpoints. |
| `src/services/temporal/workflows.py` | `EvaluationWorkflow`, which can be started by a Temporal client or an externally configured schedule. |
| `src/services/temporal/activities.py` | `run_evaluation_activity` Temporal activity. |

### Configuration

Edit `config/evaluation.yaml` to declare:
- Which Ragas metrics are computed.
- NeMo Evaluator URL and benchmark list.
- Storage backend (`json` or `postgres`).
- Desired nightly cron and regression threshold. The scheduler settings are not automatically provisioned by this service; create a Temporal schedule separately if nightly execution is required.

### Evaluation REST API

| Method | Path | Description |
|:---|:---|:---|
| `GET` | `/evaluate/health` | Liveness check. |
| `POST` | `/evaluate/ragas` | Trigger a Ragas-only run. |
| `POST` | `/evaluate/nemo` | Trigger NeMo Evaluator benchmarks. |
| `POST` | `/evaluate/run` | Full benchmark (Ragas + NeMo concurrently). |
| `GET` | `/evaluate/results` | List runs (filterable by `backend`, `status`). |
| `GET` | `/evaluate/results/{run_id}` | Full detail for a single run. |

### Dependency Notes

Ragas 0.3.x requires `tenacity<9.0.0`. The `pyproject.toml` pins were relaxed to `tenacity>=8.1.0,<9.0.0` and `requests>=2.32.3` to satisfy this. All other packages continue to function at their resolved versions.

NeMo Evaluator is a **microservice** (not a pip package). Point `NEMO_EVALUATOR_URL` to a running NVIDIA NeMo Evaluator instance. When the service is unreachable, the client gracefully returns a `FAILED` status so Ragas evaluation continues uninterrupted.