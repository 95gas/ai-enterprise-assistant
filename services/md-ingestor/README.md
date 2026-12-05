# Markdown ingestor service

Transforms extracted Markdown into searchable chunks, embeddings, Neo4j
records, and S3 artifacts. It also handles document deletion tasks.

## Layout and configuration

- `app.py`: asynchronous task API and deletion endpoint.
- `src/core/`: chunking, embedding, and ingestion implementation.
- `config/ingestion.yaml`: chunk size and overlap owned by this pipeline.
- `pyproject.toml`, `uv.lock`: isolated runtime dependencies.
- Shared model defaults and timestamp settings are in root `config/`.

## Run

```powershell
docker compose --file docker/docker-compose.yml --env-file config/secrets.env up -d --build md-ingestor
```

The host port is `8006` by default. Neo4j, PostgreSQL, Redis, and SeaweedFS are
provided by the Compose stack.
