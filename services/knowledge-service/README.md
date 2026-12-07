# Knowledge service

FastAPI API for document upload/management and hybrid knowledge retrieval. It
submits ingestion workflows to Temporal and combines Neo4j vector and full-text
retrieval with metadata and visibility filtering.

## Layout and configuration

- `app.py`: compatibility entry point; the main ASGI app is `src/api/app.py`.
- `src/api/`: retrieval, document, and ingestion routes.
- `src/retrieval/`: vector retrieval, filtering, and reranking.
- `config/retrieval.yaml`: retrieval-only reranker settings.
- `pyproject.toml`, `uv.lock`: isolated dependencies.

Shared model and system defaults are in root `config/`; shared connectors and
domain models are in `packages/common/`.

## Run

```powershell
docker compose --file docker/docker-compose.yml --env-file config/secrets.env up -d --build knowledge-service
```

Compose calls this service `knowledge-service`; its host port is `8002` by default.
The Docker image assembles the service source and `packages/common` into the
runtime import layout.
