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
to the runtime image and assembles compatibility import paths. Chat, knowledge,
and realtime services receive browser requests directly; the one-shot
`db-migrate` service applies Alembic revisions before API services start.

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

`temporal-worker` registers document workflows and the evaluation activity on
the configured orchestration queue. The Markdown-maker and ingestor each run
their own Temporal activity workers; the orchestration worker schedules work on
`ask-md-maker` and `ask-md-ingestor`. The evaluation API starts Temporal
workflows for asynchronous runs; poll `/evaluate/workflows/{workflow_id}`.

Useful checks:

```powershell
docker compose --file docker/docker-compose.yml --env-file config/secrets.env ps
docker compose --file docker/docker-compose.yml --env-file config/secrets.env logs --tail 100 chat-service knowledge-service realtime-service
```

### Chat invoke diagnostics

The final chat response is returned by the chat-service HTTP `POST .../invoke`; the WebSocket carries progress and answer updates but does not run the model. Chat-service logs include `chat_invoke stage_*` and `chat_pipeline stage_*` timing markers for access/OPA checks, input guardrails, history/retriever setup, the first pipeline event, synthesis, and output guardrails. Inspect them with:

```powershell
docker compose --file docker/docker-compose.yml --env-file config/secrets.env logs --since 5m chat-service | Select-String 'chat_invoke|chat_pipeline'
```

In local development, the GPT-2 Large jailbreak heuristic is deliberately omitted; Llama Guard and application prompt-injection checks remain active. See [Security and privacy](security_privacy_guardrails.md#local-development-jailbreak-heuristic) for the production endpoint requirement and the security trade-off.

## Observability

Prometheus scrapes service `/metrics` endpoints. Services send OTLP logs and
traces through the OpenTelemetry Collector to Loki and Tempo;
Grafana provides dashboards. Start the optional stack with:

```powershell
docker compose --file docker/docker-compose.yml --env-file config/secrets.env --profile observability up -d --build
```

Set `OTEL_ENABLED=true` only when the profile is running. Grafana is available
at `http://localhost:3000`; local demo credentials are controlled by
`GRAFANA_ADMIN_USER` and `GRAFANA_ADMIN_PASSWORD`.

## Tests

Each Python service has an isolated `pyproject.toml`, lockfile, and uv-managed
`.venv`. After changing direct dependencies, regenerate that service's lockfile
with `uv lock --project services/<service>`.

On Windows, sync each environment, check that imported top-level packages in the
service and statically reachable shared source are available, and run its
service-local pytest suite:

```powershell
./scripts/test-python-services.ps1
```

Pass service directory names to focus the run, for example:
`./scripts/test-python-services.ps1 -Service chat-service,realtime-service`.
The dependency audit checks import availability; pytest remains the behavioral
test. Functions that need a database, network service, credentials, or meaningful
input require explicit tests with suitable fixtures or mocks rather than being
called blindly by a generic test.

The currently maintained focused suites are owned by their services and shared
packages:

```powershell
cd services/chat-service
uv sync --locked --group dev
uv run python -m pytest tests

cd ../local-filesystem-agent
uv sync --locked --group dev
uv run python -m pytest tests

cd ../..
$env:PYTHONPATH = "$PWD\packages\common;$PWD"
uv run --project services/chat-service --locked pytest packages/common/tests
```

The local filesystem suite includes the real WebSocket bridge and mounted-folder
boundary checks. Shared-package tests cover chat owner-scoping, login throttling,
and Alembic baseline/rollback behavior. Rego unit tests run with
`opa test config/opa -v`. For other services, resolve the environment with
`uv sync --locked` from that service directory before adding/running its tests.

## Evaluation

The evaluation API listens on port `8012`; its YAML and datasets are under
`services/evaluation/config/`. Compose mounts result storage at `/app/data/eval_results`.
The service supports Ragas and NeMo evaluator runs; asynchronous requests are
accepted only after Temporal confirms workflow start and return a status URL.
