# Backend configuration

`settings.py` provides one typed `Settings` object to the Flask app and all
FastAPI services. It loads the YAML files in this directory, validates the
values with Pydantic, and lets environment variables override the YAML
defaults. Malformed YAML and invalid setting values fail during startup.

## Pipeline files

| File | Settings |
|---|---|
| `system.yaml` | Active theme label, HTTP port, device, and allowed origins. |
| `chat.yaml` | Chat history, per-agent LLM settings, multimodal runtime options, and Llama Guard policy. |
| `ingestion.yaml` | Chunking, date formatting, and private-document limits. |
| `models.yaml` | Selected chat, embedding, helper, document, and vision models. The defaults use OpenRouter's free `openrouter/free` chat router and `nvidia/nemotron-3.5-embed-8b:free` embedder, with local Hugging Face demo models still registered as an alternative. |
| `users.yaml` | Default account limits and configured groups/permissions. |
| `storage.yaml` | Shared S3 folder structure and optional local document path. |
| `microservices.yaml` | Shared task TTL and service execution settings. |
| `prompts.yaml` | Prompt substitution keys and streamed progress text. |
| `guardrails/config.yml`, `guardrails/prompts.yml` | NeMo Guardrails' input/output rails, OpenRouter-backed Llama Guard model, and category policy prompts. |

Use the closest pipeline file for a setting; keep credentials and other
environment-specific values out of YAML. Add a new YAML file to
`PIPELINE_CONFIGS` in `settings.py` when adding a new settings domain.

## Secrets and overrides

Copy `server/config/secrets.env.example` to `server/config/secrets.env` for
local development. This is the single shared environment file for Docker
Compose and locally launched services. PostgreSQL uses `POSTGRES_HOST`,
`POSTGRES_PORT`, `POSTGRES_DB`, `POSTGRES_USER`, and `POSTGRES_PASSWORD`; the
application builds its connection URL from those values, using `localhost`
locally and Compose's `postgres` hostname in containers. The file is ignored
by Git and Docker build contexts. In production, inject credentials through
the orchestrator's secret manager instead of baking them into an image.

For an existing setup, migrate non-empty values from `docker/.env` into
`server/config/secrets.env`. Docker Compose no longer reads `docker/.env`.

The example's PostgreSQL, Neo4j, S3, and JWT values are local-demo defaults,
not secure deployment credentials.

The checked-in model selection uses OpenRouter's free tier:
`openrouter/free` for chat/helper/document/vision generation and
`nvidia/nemotron-3.5-embed-8b:free` for 4096-dimensional embeddings. A free
`OPENROUTER_API_KEY` is still required (create one at
https://openrouter.ai/settings/keys); `OPENROUTER_SITE_URL` and
`OPENROUTER_APP_NAME` are optional attribution headers sent with each request.
If your OpenRouter account exposes the embedder without the `:free` suffix, set
`actual_model_name` to `nvidia/nemotron-3.5-embed-8b` instead.
The local Hugging Face demo models (`google/gemma-3-270m-it` and
`sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2`, 384 dimensions)
remain registered under `models_info.providers.huggingface` and can be selected
by changing the model references in `models.yaml`. Gemma's Hugging Face
repository requires accepting Google's model terms while signed in; set
`HUGGINGFACE_API_TOKEN` in `server/config/secrets.env` after accepting them.
Model weights are downloaded on first use and cached by Hugging Face.

Process environment variables override the shared env file. For example,
`POSTGRES_HOST`, `NEO4J_PASSWORD`, and `OPENROUTER_API_KEY` can be set directly.
`THEME` selects an optional prompt asset subdirectory; it no longer selects a
nested deployment configuration tree.

Google service-account credentials are supplied as a local
`google_credentials.json` file or by setting
`GOOGLE_CREDENTIALS_PATH` to an externally mounted file. The file is ignored
by Git and Docker build contexts. For Compose deployments, mount the credential
read-only into each service that needs it and set `GOOGLE_CREDENTIALS_PATH` to
that in-container path using a Compose override; never add the credential to
the image.
