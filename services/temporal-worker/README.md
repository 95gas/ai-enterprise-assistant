# Temporal worker

Runs the durable document-processing workflows and their extraction, ingestion,
and deletion activities. It is a worker process, not an HTTP API.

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

The worker uses the `demo-microservices` task queue by default and calls
`md-maker` and `md-ingestor` over the Compose network.
