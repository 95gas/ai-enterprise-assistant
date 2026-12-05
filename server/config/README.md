# Backend configuration

`SettingsManager` provides one typed `Settings` object to the Flask app and
all FastAPI services. `SettingsManager.get_instance().get_settings()` loads
and validates the configuration once; environment variables override YAML
defaults. Malformed YAML and invalid setting values fail at first access.

## Configuration files

| File | Settings |
|---|---|
| `system.yaml` | Active theme label, HTTP port, device, allowed origins, microservice task TTL, and S3 shared-folder structure. |
| `chat.yaml` | Chat history, web-search and attachment limits, chat-task LLM configurations, and NeMo guardrails under `guardrail.llm` and `guardrail.rails`. |
| `ingestion.yaml` | Chunking, date formatting, private-document limits, the document-processing LLM, and the configured embedder. |
| `users.yaml` | Token-limit enforcement, default account limits, and configured groups/permissions. |
| `evaluation.yaml` | Evaluation LLM settings, enabled evaluators, metrics, datasets, and result storage. The model uses the shared `LLMConfig`; metric-specific prompts remain managed by Ragas. |
| `opa/rbac.rego` | Canonical Rego policy loaded by Docker Compose and mirrored into the Helm chart. Rego tests are in `server/tests/opa/`. The application fails closed if OPA is unavailable. |

Use the closest pipeline file for a setting; keep credentials and other
environment-specific values out of YAML. Only the settings files listed in
`PIPELINE_CONFIGS` are merged into the typed `Settings` object. Evaluation
loads its own configuration separately.

The optional Google Workspace integration is environment-configured rather
than YAML-configured. Set `ENABLE_GOOGLE_WORKSPACE=true` and provide the OAuth
client ID/secret, exact redirect URI, and stable Fernet token-encryption key in
`secrets.env` or the deployment secret manager. See
[`docs/google_workspace_integration.md`](../../docs/google_workspace_integration.md)
for OAuth setup and user-isolation details.

`credentials.token_limit_enabled` in `users.yaml` toggles overall and per-model
token-limit enforcement. The default account and model quota is 1,000,000
tokens. Existing database accounts and model limits keep their stored values;
run `python -m scripts.reset_token_usage --email <user-email> --sync-limit`
from `server` to reset that user's usage window and sync their stored quotas to
the configured default. Omit `--sync-limit` to reset usage without changing
quota values.

`LLMConfig` is the shared execution schema for chat and document-processing LLMs.
The ingestion embedder uses a separate typed model/provider/dimensions schema.
Each task uses the model configured for it in YAML; chat and ingestion model
settings are colocated with their corresponding pipeline settings. Service-local
Markdown prompt templates remain beside their owning services.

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

The checked-in settings configure OpenRouter's `openai/gpt-6-luna` model for
chat, helper, vision, and document-generation tasks; `ingestion.yaml` separately
selects `qwen/qwen3-embedding-8b` for 4096-dimensional embeddings. An
`OPENROUTER_API_KEY` is required (create one at
https://openrouter.ai/settings/keys); `OPENROUTER_SITE_URL` and
`OPENROUTER_APP_NAME` are optional attribution headers sent with each request.
To change a task's model, edit its entry in the corresponding YAML file. There
is no runtime model picker. Model credentials remain in
`server/config/secrets.env`, not YAML.

Process environment variables override the shared env file. For example,
`POSTGRES_HOST`, `NEO4J_PASSWORD`, and `OPENROUTER_API_KEY` can be set directly.
`THEME` selects an optional prompt asset subdirectory; it no longer selects a
nested deployment configuration tree.

Google service-account credentials are supplied as a local
`google_credentials.json` file (use `google_credentials.json.example` as a
placeholder-only reference) or by setting
`GOOGLE_CREDENTIALS_PATH` to an externally mounted file. The file is ignored
by Git and Docker build contexts. For Compose deployments, mount the credential
read-only into each service that needs it and set `GOOGLE_CREDENTIALS_PATH` to
that in-container path using a Compose override; never add the credential to
the image.
