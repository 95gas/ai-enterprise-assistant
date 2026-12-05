# Shared application configuration

This directory contains defaults and assets shared by more than one service.
The common `config.settings.SettingsManager` loads `system.yaml`, `models.yaml`,
and `users.yaml`, then overlays the selected service's YAML from
`services/<service>/config/`. Set `ASKME_SERVICE` in the process environment to
select that overlay. The legacy gateway uses overlays from chat, ingestion, and
retrieval to preserve its compatibility routes.

## Shared files

| File | Purpose |
| --- | --- |
| `settings.py` | Typed settings models, environment loading, and service overlays. |
| `system.yaml` | Shared application defaults, ports, CORS origins, storage layout, timestamps, and document quota. |
| `models.yaml` | Model definitions reused by chat, document-processing, and retrieval services. Credentials still come from environment variables. |
| `users.yaml` | Shared account defaults, token limits, email-specific group mappings, and include/exclude permission rules used by auth and compatibility routes. |
| `logger_config.yaml` | Shared Uvicorn logging configuration. |
| `opa/rbac.rego` | Canonical OPA policy; the Helm chart contains the deployment copy. |
| `secrets.env.example` | Local Compose environment template. Copy it to the ignored `config/secrets.env`. |

Service-owned settings live alongside their service:

- `services/chat-service/config/chat.yaml`
- `services/md-ingestor/config/ingestion.yaml`
- `services/retriever-service/config/retrieval.yaml`
- `services/evaluation/config/evaluation.yaml` and `datasets/`

Keep YAML free of credentials. Docker and production deployments should inject
secrets through environment variables or a secret manager; do not bake
`config/secrets.env`, `google_credentials.json`, or `secret_key.txt` into images.

For a local Compose environment:

```powershell
if (-not (Test-Path config/secrets.env)) {
  Copy-Item config/secrets.env.example config/secrets.env
}
```

Set `OPENROUTER_API_KEY` and replace development-only passwords and signing
secrets before using the stack beyond local development. For the local
filesystem agent, configure `FILESYSTEM_AGENT_TOKENS` with the per-user token
map described in [the filesystem guide](../docs/local_filesystem.md).

Group names and upload permissions have distinct meanings and provisioning
paths. See [Permissions and groups](../docs/permissions_and_groups.md) for the
OPA grants, `create_user.py` examples, and `credentials.groups`/
`credentials.permissions` configuration semantics.
