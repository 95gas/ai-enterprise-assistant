# AskMe Enterprise Assistant

AskMe is a multi-service conversational AI and knowledge platform. It combines
chat orchestration, hybrid document retrieval, document conversion and
indexing, human approval gates, and a React/TypeScript web client.

## Architecture at a glance

```mermaid
flowchart LR
    UI --> CHAT[Chat service]
    UI --> KNOWLEDGE[Knowledge service]
    UI --> RT[Realtime service]
    CHAT --> AUTH[Authentication service]
    CHAT --> PG[(PostgreSQL)]
    CHAT --> NEO
    CHAT --> REDIS[(Redis)]
    KNOWLEDGE --> TEMP[Temporal workflows]
    TEMP --> MAKER[Markdown maker]
    TEMP --> INGEST[Markdown ingestor]
    KNOWLEDGE --> NEO[(Neo4j)]
    INGEST --> NEO
    INGEST --> S3[(S3-compatible storage)]
    AUTH --> PG[(PostgreSQL)]
    CHAT -.->|Socket.IO events| REDIS
    KNOWLEDGE -.->|document events| REDIS
    INGEST -.->|progress events| REDIS
    REDIS --> RT
    LOCAL[Per-user local filesystem agent] <-->|Authenticated outbound WebSocket| CHAT
```

The API services own their domains: chat routes are served by `chat-service`,
document and retrieval routes by `knowledge-service`, and browser realtime
connections by `realtime-service`. Document workers publish progress through the
shared Redis-backed Socket.IO manager.

## Services

Each Python service owns a `pyproject.toml` and `uv.lock`. The Docker builder
uses that service's environment and assembles the source into the import layout
currently used by the service entry point.

| Service | Responsibility | Details |
| --- | --- | --- |
| Authentication | Login, JWT identity, and OPA authorization | [README](services/auth-service/README.md) |
| Chat | Chat API, agent orchestration, HITL, Harness FileSystem | [README](services/chat-service/README.md) |
| Knowledge | Hybrid search, document APIs, and ingestion submission | [README](services/knowledge-service/README.md) |
| Realtime | Authenticated Socket.IO connections for chat and document progress | [README](services/realtime-service/README.md) |
| Markdown maker | Document extraction and Markdown conversion | [README](services/md-maker/README.md) |
| Markdown ingestor | Chunking, embeddings, indexing, and deletion | [README](services/md-ingestor/README.md) |
| Temporal worker | Durable extraction/ingestion/deletion workflows | [README](services/temporal-worker/README.md) |
| Evaluation | Ragas and NeMo benchmark API | [README](services/evaluation/README.md) |
| Local filesystem agent | Per-user mounted host-folder access | [README](services/local-filesystem-agent/README.md) |

`packages/common/` holds shared domain and infrastructure source. The
microservice Docker build copies it into each image that uses the common
builder; each service still resolves dependencies from its own lockfile.

## Development with Docker Compose

Requirements: Docker Engine/Desktop with Compose v2, and an OpenRouter API key
for the default model configuration.

1. Create the local environment file:

   ```powershell
   if (-not (Test-Path config/secrets.env)) {
     Copy-Item config/secrets.env.example config/secrets.env
   }
   ```

2. Set `OPENROUTER_API_KEY` in `config/secrets.env`. Replace development-only
   database, JWT, and service secrets before sharing a development environment.

3. Start the application and its dependencies:

   ```powershell
   docker compose --file docker/docker-compose.yml --env-file config/secrets.env up -d --build
   ```

   Or use the root launcher to choose services:

   ```powershell
   .\start-dev.ps1
   .\start-dev.ps1 -Service chat-service
   ```

4. Optionally provision the development test users. The script prompts for one
   password and applies it to these local-only accounts; choose a password that
   is not used anywhere else:

   ```powershell
   docker compose --file docker/docker-compose.yml --env-file config/secrets.env exec auth-service python -m scripts.create_demo_users
   ```

   These are development-only accounts:

   | Account | Access | Document visibility groups |
   | --- | --- | --- |
   | `sales.reader@example.com` | Document search | `demo-sales` |
   | `sales.uploader@example.com` | Document search, common uploads | `demo-sales` |
   | `hr.reader@example.com` | Document search | `demo-hr` |
    | `cross-team.reader@example.com` | Document search | `demo-sales`, `demo-hr` |
    | `private.uploader@example.com` | Document search, private uploads | `demo-private` |
     | `web.researcher@example.com` | Web search and filesystem tools (filesystem also needs a connected local agent and saved path grants) | — |
     | `local.admin@example.com` | Development admin, web and document search, filesystem tools (requires agent and path grants), common and private uploads | `demo-sales`, `demo-hr`, `demo-private` |

    `local.admin@example.com` is a development-only administrator with all
    currently defined OPA actions and visibility across the demo document groups.
    The provisioning script prompts for the shared local password. Local
    filesystem and Google Workspace access still require their separate setup;
    do not use this account in production.

   To try document visibility, sign in as `sales.uploader@example.com`, upload
   a document to the common collection, and assign visibility group
   `demo-sales`. The sales and cross-team readers should be able to find it;
   the HR reader should not. Assign `demo-hr` to an HR document to test the
   reverse, or both groups to make a document visible to both teams. Collection
   selection (common/private) controls upload permission; visibility groups
   control document access. See [Permissions and groups](docs/permissions_and_groups.md#development-personas-and-document-visibility)
   for more detail.

5. Create an individual account instead, if needed:

   ```powershell
   docker compose --file docker/docker-compose.yml `
      --env-file config/secrets.env exec auth-service `
      python -m scripts.create_user --email you@example.com --name "Your Name"
   ```

   The command prompts for a password. By default, this account can use chat
   but is not granted web or document search, and cannot upload documents unless
   a matching central permission rule is configured. Assign tool access with
   groups and upload access with the explicit flags below. For
   example, create a user with web search and common-collection uploads:

   ```powershell
   docker compose --file docker/docker-compose.yml `
      --env-file config/secrets.env exec auth-service `
     python -m scripts.create_user `
       --email analyst@example.com `
       --name "Analyst" `
       --groups web-search-enabled `
       --upload-common
   ```

   Available search groups are `web-search-enabled` and
   `document-search-enabled`; assign both as a comma-separated value to enable
   both tools. `demo-full-access` enables both search tools, but is not an admin
   role. `--upload-common` and `--upload-private` independently grant uploads to
   the common and private document collections. For example, a document-search
   user with access to both upload targets can be created with
   `--groups "document-search-enabled" --upload-common --upload-private`.

   For a single administrator, `--groups admin` grants the broad OPA override:
   it allows every action currently defined in the policy, including actions
   beyond search. Use it sparingly; prefer the specific groups and upload flags
   above for ordinary users. These controls and the user/group configuration
   file are documented in [Permissions and groups](docs/permissions_and_groups.md).

   A newly created user can also be assigned or updated later by running the
   same command for that email. Group membership and upload flags are saved on
   the account. Email-specific rules in `config/users.yaml` can add or replace
   groups during login; see the permissions guide for how those rules interact
   with the saved account.

6. Open `http://localhost:5173`. Service API docs are available on their local
    ports: chat `8001`, knowledge `8002`, auth `8003`, Markdown maker `8005`,
    Markdown ingestor `8006`, realtime `8007`, and evaluation `8012`.

Temporal UI is at `8233`, Neo4j Browser at `7474`, and SeaweedFS S3 at `8333`. See
[`docker/docker-compose.yml`](docker/docker-compose.yml) for port overrides and
the optional `observability` profile.

This Compose stack is for development: it runs the Vite dev server and includes
development-oriented infrastructure defaults. For production, build the
production images with [`docker/docker-compose.production-build.yml`](docker/docker-compose.production-build.yml)
and deploy the application with the Helm chart. See
[`docs/production_deployment.md`](docs/production_deployment.md) for the
production workflow; production infrastructure dependencies are managed
separately.

## Configuration

- Root `config/` contains shared settings, common model defaults, user defaults,
  OPA policy, and the secrets template. Copy the template to the ignored local
  `config/secrets.env`; do not commit secret values.
- Service-only YAML lives beside its service: chat settings under
  `services/chat-service/config/`, retrieval and ingestion settings under their
  service folders, and evaluation settings/datasets under
  `services/evaluation/config/`.
- `ASKME_SERVICE` selects the service overlay used by the shared settings
  loader. Compose sets it for each backend.
- The local filesystem agent requires a unique token per user. Configure the
  server-side `FILESYSTEM_AGENT_TOKENS` email-to-token map and follow
  [`docs/local_filesystem.md`](docs/local_filesystem.md).

More detail: [`config/README.md`](config/README.md).

## Development and tests

Install a service's locked environment from its folder:

```powershell
cd services/chat-service
uv sync --locked --group dev
uv run python -m pytest tests
```

The local filesystem agent has its own project and tests:

```powershell
cd services/local-filesystem-agent
uv sync --locked --group dev
uv run python -m pytest tests
```

Build the web client with `cd client; yarn install; yarn build`. For local
integrated runtime, Docker Compose is the supported path: the current service
entry points rely on the compatibility source layout assembled by the Docker
builder.

## Repository map

```text
client/                         React, TypeScript, and Vite web client
config/                         Shared runtime settings and secrets template
services/<service>/             Independently locked Python services
packages/common/                Shared domain/infrastructure source
docker/                         Compose, image builders, and observability
deploy/helm/                    Kubernetes chart
docs/                           Architecture and operational guides
scripts/                        Repository-level administration utilities
```

## Documentation

- [Documentation index](docs/README.md)
- [Permissions, groups, and tool access](docs/permissions_and_groups.md)
- [Codebase structure and service boundaries](docs/codebase_structure.md)
- [System architecture](docs/system_architecture.md)
- [API and real-time behavior](docs/api_and_realtime_spec.md)
- [Multi-agent orchestration](docs/multi_agent_and_workflows.md)
- [Deployment, observability, and testing](docs/deployment_observability_testing.md)
- [Hybrid RAG and document ingestion](docs/hybrid_rag_and_ingestion.md)
- [Database storage and schema](docs/database_storage_and_schema.md)
- [Security, privacy, and guardrails](docs/security_privacy_guardrails.md)
- [EU AI Act readiness (preliminary)](docs/ai_act_readiness.md)
- [Google Workspace integration](docs/google_workspace_integration.md)
- [Local filesystem access](docs/local_filesystem.md)
- [Python code agent and testing](docs/python_code_testing.md)
- [Frontend and white-labeling](docs/frontend_and_whitelabel.md)
- [Scalability and architecture recommendations](docs/scalability_and_architecture.md)
- [OPA implementation status](docs/opa_implementation_gap.md)
- [Production deployment](docs/production_deployment.md)
- [Oracle Cloud Always Free deployment](docs/oracle_always_free_deployment.md)
- [Helm chart guide](deploy/helm/ai-enterprise-assistant/README.md)
