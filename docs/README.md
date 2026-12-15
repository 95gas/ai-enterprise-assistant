# Documentation

Start with the [root README](../README.md) for setup and the service overview.
Each deployable Python application also has a README under `services/`.

## Architecture and code

| Guide | Focus |
| --- | --- |
| [Codebase structure](codebase_structure.md) | Repository layout, service boundaries, shared source, and Docker assembly. |
| [System architecture](system_architecture.md) | Runtime topology, stores, workflows, and service responsibilities. |
| [Multi-agent orchestration](multi_agent_and_workflows.md) | Chat planning, specialists, progress reporting, and approval gates. |
| [API and real-time behavior](api_and_realtime_spec.md) | Gateway and FastAPI endpoints, authentication, and streaming contracts. |
| [Hybrid RAG and ingestion](hybrid_rag_and_ingestion.md) | Parsing, chunking, provenance, indexing, filtering, and retrieval. |
| [Database storage and schema](database_storage_and_schema.md) | PostgreSQL, Neo4j, S3, Redis, and evaluation storage. |

## Integrations and safety

| Guide | Focus |
| --- | --- |
| [Permissions and groups](permissions_and_groups.md) | User provisioning, OPA groups, search/upload entitlements, document visibility, and tool-specific controls. |
| [Security and privacy](security_privacy_guardrails.md) | Identity, OPA, PII redaction, guardrails, and secret handling. |
| [EU AI Act readiness](ai_act_readiness.md) | Preliminary repository review, scope questions, and deployment-readiness checklist; not a compliance determination. |
| [Google Workspace](google_workspace_integration.md) | OAuth, per-user credentials, MCP tools, and approval policy. |
| [Local filesystem](local_filesystem.md) | Per-user Docker agent, outbound WebSocket, grants, and write approvals. |
| [Python code agent](python_code_testing.md) | CodeAgent sandbox, DockerExecutor, search, and approvals. |

## Operations

| Guide | Focus |
| --- | --- |
| [Continuous integration](ci.md) | CI triggers, validation and security jobs, and when container images are published and signed. |
| [Deployment, observability, and testing](deployment_observability_testing.md) | Compose, service checks, telemetry, and development tests. |
| [Production deployment](production_deployment.md) | Helm, managed dependencies, image publishing, and production operations. |
| [Oracle Cloud Always Free](oracle_always_free_deployment.md) | Single-node OCI deployment with k3s, the Helm chart, and separately provisioned dependencies. |
| [Architecture and scalability recommendations](scalability_and_architecture.md) | Known operational constraints and future scale-out work. |
| [OPA implementation status](opa_implementation_gap.md) | Active policy enforcement path and remaining boundaries. |
| [Frontend and white-labeling](frontend_and_whitelabel.md) | Client routes, translations, tenant assets, and builds. |

## Repository map

```text
client/                         React/TypeScript web client
config/                         Shared settings, models, secrets template, and OPA policy
services/                       APIs, realtime delivery, workers, evaluation, local agent
  auth-service/
  chat-service/
  evaluation/
  realtime-service/
  local-filesystem-agent/
  md-ingestor/
  md-maker/
  knowledge-service/
  temporal-worker/
packages/common/                Shared domain and infrastructure source
docker/                         Compose and image definitions
deploy/helm/                    Kubernetes deployment
docs/                           Architecture and operational guides
```

Use the service README for its entry point, owned configuration, lockfile, and
Compose name. Shared configuration and service overlays are described in
[`config/README.md`](../config/README.md).
