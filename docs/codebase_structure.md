# Codebase structure

This repository is a Python/React monorepo. Each Python application owns its
project metadata and lockfile; shared domain and infrastructure code lives in
`packages/common/`.

## Repository map

```text
ai-enterprise-assistant/
├── client/                         React, TypeScript, and Vite frontend
├── config/                         Shared settings, models, OPA policy, secrets template
├── services/
│   ├── auth-service/                Authentication and authorization API
│   ├── chat-service/                Chat API, agents, tools, and Harness FileSystem
│   ├── evaluation/                  Ragas/NeMo evaluation API and service config
│   ├── knowledge-service/             Knowledge retrieval and document APIs
│   ├── local-filesystem-agent/       Per-user Docker workspace agent
│   ├── md-ingestor/                  Chunking, embeddings, indexing, deletion
│   ├── md-maker/                     Document parsing and Markdown conversion
│   ├── realtime-service/               Authenticated Socket.IO endpoint
│   └── temporal-worker/               Workflow and activity worker
├── packages/common/                  Shared domain and infrastructure source
├── docker/                           Compose, Dockerfiles, and observability
├── deploy/helm/                      Kubernetes chart
├── docs/                             Architecture and operations guides
├── scripts/                          Repository-level administrative scripts
└── start-dev.ps1                     Compose-based development launcher
```

## Projects and image assembly

Every Python service directory has its own `pyproject.toml` and `uv.lock`. These
locks are intentionally independent; for example, Chat uses Pydantic AI/Harness
while Markdown Maker retains its Marker-compatible environment.

`docker/services/Dockerfile.microservice` installs the selected service lock,
copies the common source, and assembles that service's source under the
compatibility import layout used by its app entry point. `packages/common/src`
is copied into each image built with this shared builder; it is source code, not
a separate container or shared runtime environment. Only Markdown Maker selects
the `document-tools` build stage to install FFmpeg, Poppler, and Tesseract; other
service images do not include the `apt-get` stage. The combined backend image
retains those document tools because it also includes Markdown Maker, plus the
X11 runtime libraries required by its combined lock's non-headless OpenCV wheel.
`docker/services/Dockerfile`
assembles the combined backend image used by Helm from `docker/backend-runtime`'s
dependency lock and the service-owned source trees.
The one-shot `db-migrate` Compose job uses `docker/db-migrate/` and its own small
lockfile instead of installing the chat service's agent and model dependencies.

## Configuration ownership

- Root `config/` contains shared settings/loading code, system defaults,
  cross-service model defaults, user defaults, OPA policy, and the local secrets
  template. Keep actual secrets in the ignored `config/secrets.env` or a secret
  manager.
- Service-only settings live beside their owner: Chat in
  `services/chat-service/config/`, chunking in
  `services/md-ingestor/config/`, retrieval in
  `services/knowledge-service/config/`, and evaluation settings/datasets in
  `services/evaluation/config/`.
- `ASKME_SERVICE` selects the service overlay. Each deployed API service has its
  own configuration.

See [`config/README.md`](../config/README.md) for details.

## API and realtime ownership

The frontend routes chat APIs to `chat-service`, document and retrieval APIs to
`knowledge-service`, and browser Socket.IO connections to `realtime-service`.
There is no API gateway service; the frontend routes directly to the chat,
knowledge, and realtime services.

## Main flows

### Chat and local files

```text
React client -> chat-service -> auth-service / PostgreSQL / Neo4j retrieval
                           -> chat specialists and Pydantic AI Harness FileSystem
local Docker agent --authenticated outbound WebSocket--> chat-service
```

Filesystem reads and writes are scoped to user grants under one mounted host
folder. Mutations require explicit HITL approval and are rechecked by the local
agent.

### Document ingestion

```text
React client -> knowledge-service -> Temporal workflow
                                   -> md-maker -> md-ingestor -> Neo4j / S3
Chat and ingestion workers --Redis Socket.IO queue--> realtime-service -> browser
```

### Authentication and policy

```text
client -> auth-service -> PostgreSQL user records
                       -> OPA policy decisions
```

PostgreSQL, Redis, Neo4j, SeaweedFS, Temporal, OPA, and SearXNG are infrastructure
services in Compose, not Python source packages. Prometheus, Loki, Tempo, the
OpenTelemetry Collector, and Grafana are available through the observability
profile.
