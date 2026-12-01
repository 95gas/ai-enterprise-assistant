# Backend configuration

`SettingsManager` provides one typed `Settings` object to the Flask app and
all FastAPI services. `SettingsManager.get_instance().get_settings()` loads
and validates the configuration once; environment variables override YAML
defaults. Malformed YAML and invalid setting values fail at first access.

## Configuration files

| File | Settings |
|---|---|
| `system.yaml` | Active theme label, HTTP port, device, and allowed origins. |
| `chat.yaml` | Chat history, web-search and attachment limits, and separate LLM settings for intent routing, web/document search, file reading, vision, Markdown writing, code, and answer synthesis. Each LLM uses the same validated schema, with its system and user prompt templates colocated with its model settings. |
| `ingestion.yaml` | Chunking, date formatting, and private-document limits. |
| `models.yaml` | Selected chat, embedding, helper, document, and vision models. The configured OpenRouter models are `openai/gpt-6-luna` and `qwen/qwen3-embedding-8b`; local Hugging Face demo models are also registered as alternatives. |
| `users.yaml` | Default account limits and configured groups/permissions. |
| `microservices.yaml` | Shared task TTL and service execution settings. |
| `evaluation.yaml` | Evaluation LLM settings, enabled evaluators, metrics, datasets, and result storage. The model uses the shared `LLMConfig`; metric-specific prompts remain managed by Ragas. |
| `storage.yaml` | Shared S3 folder structure. Loaded directly by the S3 connector. |
| `opa/rbac.rego` | Policy source for a separately deployed OPA server; the local fallback policy is implemented in `src/services/authentication/opa.py`. |
| `guardrails/config.yml`, `guardrails/prompts.yml` | NeMo Guardrails' input/output rails, OpenRouter-backed Llama Guard model, and category policy prompts. These retain NeMo's required configuration and task-prompt formats. |

Use the closest pipeline file for a setting; keep credentials and other
environment-specific values out of YAML. Only the settings files listed in
`PIPELINE_CONFIGS` are merged into the typed `Settings` object. Evaluation,
S3, and NeMo Guardrails load their own configuration files directly.

`LLMConfig` is the shared execution schema for chat-agent and evaluation LLMs.
`models.yaml` is a provider/model catalog (including embedding dimensions), not
an execution-prompt configuration. NeMo Guardrails is loaded by its own parser,
so its model and prompt files must keep NeMo's native format.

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

The checked-in model selection uses OpenRouter's `openai/gpt-6-luna` model for
chat/helper/document/vision generation and `qwen/qwen3-embedding-8b` for
4096-dimensional embeddings. An `OPENROUTER_API_KEY` is required (create one at
https://openrouter.ai/settings/keys); `OPENROUTER_SITE_URL` and
`OPENROUTER_APP_NAME` are optional attribution headers sent with each request.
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
