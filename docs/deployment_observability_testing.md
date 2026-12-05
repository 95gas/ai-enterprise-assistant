# Deployment, observability, and testing

## Docker Compose

Create the ignored root environment file and set the provider key:

```powershell
Copy-Item config/secrets.env.example config/secrets.env
```

Start the Compose stack from the repository root:

```powershell
docker compose --file docker/docker-compose.yml --env-file config/secrets.env up -d --build
```

The Compose file builds each Python API/worker with its own service project and
lockfile. `docker/services/Dockerfile.microservice` adds `packages/common/src`
to the runtime image and assembles compatibility import paths. The Flask
compatibility gateway is the Compose service `server`, built with
`docker/services/Dockerfile`; its source project is `services/gateway-service/`.
The gateway initializes the relational schema before serving requests.

Use `start-dev.ps1` for the same Compose-backed startup, or select only the
needed Compose service:

```powershell
.\start-dev.ps1 -Service chat-service
docker compose --file docker/docker-compose.yml --env-file config/secrets.env logs -f chat-service
```

Root `config/` contains shared settings and the secrets template. Chat,
retrieval, ingestion, and evaluation configuration is owned by the corresponding
service under `services/<service>/config/`. See [`config/README.md`](../config/README.md).

## Temporal and document processing

`temporal-worker` registers extraction, ingestion, and deletion activities on
the configured task queue. It calls `md-maker` and `md-ingestor`; the retriever
service starts the document workflows. Evaluation has REST background tasks;
the evaluation workflow definition is not currently registered with a matching
worker activity.

Useful checks:

```powershell
docker compose --file docker/docker-compose.yml --env-file config/secrets.env ps
docker compose --file docker/docker-compose.yml --env-file config/secrets.env logs --tail 100 server chat-service rag-service
```

## Observability

Prometheus scrapes service `/metrics` endpoints. When enabled, the gateway sends
OTLP logs and traces through the OpenTelemetry Collector to Loki and Tempo;
Grafana provides dashboards. Start the optional stack with:

```powershell
docker compose --file docker/docker-compose.yml `
  --env-file config/secrets.env --profile observability up -d --build
```

Set `OTEL_ENABLED=true` only when the profile is running. Grafana is available
at `http://localhost:3000`; local demo credentials are controlled by
`GRAFANA_ADMIN_USER` and `GRAFANA_ADMIN_PASSWORD`.

## Tests

The currently maintained focused suites are owned by their services:

```powershell
cd services/chat-service
uv sync --locked --group dev
uv run python -m pytest tests

cd ../local-filesystem-agent
uv sync --locked --group dev
uv run python -m pytest tests
```

The local filesystem suite includes the real WebSocket bridge and mounted-folder
boundary checks. For other services, resolve the environment with
`uv sync --locked` from that service directory before adding/running its tests.

## Evaluation

The evaluation API listens on port `8012`; its YAML and datasets are under
`services/evaluation/config/`. Compose mounts result storage at `/app/data/eval_results`.
The service supports Ragas and NeMo evaluator runs; asynchronous API requests
use process-local FastAPI background tasks, so use a durable workflow before
relying on restart-safe evaluation runs.
