# Markdown maker service

Document extraction service. It accepts processing tasks, extracts content from
PDF, Office, HTML, text, and image inputs, and produces structured Markdown with
OCR and optional model-assisted descriptions.

## Layout and configuration

- `app.py`: FastAPI task API, including fast and full extraction modes.
- `src/core/`: parsers, partitioning, language detection, and document schemas.
- `pyproject.toml`, `uv.lock`: Marker-compatible dependency set, isolated from
  the chat service's modern Pydantic AI/OpenAI environment.
- Shared document-model defaults are in root `config/models.yaml`.

## Run

```powershell
docker compose --file docker/docker-compose.yml --env-file config/secrets.env up -d --build md-maker
```

The host port is `8005` by default. The service shares the document-staging
volume with the ingestion worker and ingestor.
