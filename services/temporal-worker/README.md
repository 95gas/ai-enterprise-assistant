# Temporal worker

Runs durable document-processing and evaluation workflows. Extraction, ingestion,
and deletion activities are polled by workers in the Markdown-maker and ingestor
services on dedicated task queues. This is an orchestration worker, not an HTTP API.

## Layout and configuration

- `src/worker.py`: connects to Temporal and registers the worker.
- `src/workflows.py`, `src/activities.py`: workflow and activity definitions.
- `pyproject.toml`, `uv.lock`: isolated worker dependencies.

Connection address, namespace, task queue, and enablement come from environment
variables in `config/secrets.env` or the deployment environment.

## Run

```powershell
docker compose --file docker/docker-compose.yml --env-file config/secrets.env up -d --build temporal-worker
```

The orchestration worker uses `TEMPORAL_MICROSERVICES_TASK_QUEUE` (Compose
defaults to `demo-microservices`). Document activities use `ask-md-maker` and
`ask-md-ingestor`; those workers start with their respective service processes.
