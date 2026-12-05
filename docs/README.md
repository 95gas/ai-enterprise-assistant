# `ai-enterprise-assistant` — Technical Documentation Hub

Welcome to the engineering documentation for **`ai-enterprise-assistant`**, an enterprise-grade Retrieval-Augmented Generation (RAG) and conversational AI platform.

The root [README](../README.md) provides the system overview. The documents below expand specific areas with implementation structure, detailed contracts, operational instructions, or production recommendations.

---

## Documentation Suite Map

| Document | Scope & Audience |
| :--- | :--- |
| **[Codebase Structure & Function-Calling Flow](codebase_structure.md)** | Folder/file responsibilities, package boundaries, key entry points, and the main chat, upload, retrieval, ingestion, and authentication call paths. |
| **[System & Microservices Architecture](system_architecture.md)** | Module-level service boundaries, shared connectors, configuration ownership, persistence details, and request-flow topology beyond the README architecture summary. |
| **[Chat Agent and Tools](multi_agent_and_workflows.md)** | Specialist responsibilities and dependencies, per-agent configuration, progress reporting, citations, approval gates, and smolagents Docker execution. |
| **[Python Code Agent and Testing](python_code_testing.md)** | smolagents CodeAgent, OpenRouter, DockerExecutor setup, SearXNG search, approvals, generated Python tests, and `.py` downloads. |
| **[Google Workspace Integration](google_workspace_integration.md)** | User opt-in, Google OAuth, encrypted per-user grants, upstream MCP tools, and approval controls for email reads and Workspace mutations. |
| **[Local filesystem access](local_filesystem.md)** | Pydantic AI Harness tools, isolated filesystem service, Windows companion installation, per-user path grants, and approval-gated mutations. |
| **[Implementing ReAct in the Chat Orchestrator](react_implementation_plan.md)** | Why the current pipeline is plan-execute only, and the concrete PydanticAI steps, budgets, safety controls and tests needed to replace it with a ReAct loop. |
| **[Vector RAG & Document Ingestion Pipeline](hybrid_rag_and_ingestion.md)** | Step-by-step parsing, enrichment, chunking, provenance, Neo4j indexing, access filtering, retrieval, and real-time ingestion status. |
| **[API Reference & Real-Time Streaming](api_and_realtime_spec.md)** | Detailed gateway routes and payloads, cookie/JWT authentication, Socket.IO events, document progress stages, and internal service contracts. |
| **[Database Storage & Schema](database_storage_and_schema.md)** | PostgreSQL tables, Neo4j chunk/index structure, S3 object keys, Redis coordination state, and evaluation-run storage. |
| **[Security, Privacy & Guardrails](security_privacy_guardrails.md)** | Redaction scope and boundaries, input/output rails, OPA actions and fail-closed behavior, document-level filters, and credential handling. |
| **[Frontend & White-Label Architecture](frontend_and_whitelabel.md)** | Provider and component responsibilities, route/API module map, localized content, tenant assets, and tenant-specific build steps. |
| **[Deployment, Observability & Testing](deployment_observability_testing.md)** | Compose deployment and operations, Temporal worker setup, observability dashboards, test suite, evaluation configuration/API, and backend requirements. |
| **[Production Deployment Guide](production_deployment.md)** | Local Kubernetes smoke testing, production deployment on GKE, EKS, and AKS, Docker image publishing, Helm installation, managed dependencies, and operational readiness. |
| **[Architecture & Scalability Recommendations](scalability_and_architecture.md)** | Deployment risks and constraints, target replica-safe topology, Kubernetes packaging, production-readiness gaps, and phased recommendations. |

---

## High-Level Technology Stack

| Layer | Technologies & Frameworks |
| :--- | :--- |
| **Frontend Client** | React, TypeScript, Vite, Tailwind CSS, Shadcn/Radix UI, Lingui (`en`, `it`, `zh`), PDF.js, WebSockets |
| **API Gateway & Services** | Python 3.11, Flask/Flask-SocketIO gateway, FastAPI internal services, Pydantic, `uv` dependency management |
| **Chat Agent & Tooling** | PydanticAI orchestrator, smolagents CodeAgent, OpenRouter, SearXNG search adapter, DockerExecutor, and approval-gated code tasks |
| **Workflow Orchestration** | Temporal (`workflows.py`, `activities.py`, `worker.py`) |
| **Retrieval & Knowledge** | Hybrid vector/full-text search over Neo4j, UUIDv7 `KnowledgeSourceID` Provenance (`provenance.py`), Cross-Encoder/LLM Reranker |
| **Document Processing** | Multi-format Parsers (PDF, Office, Generic), VLM/LLM Image, Slide & Table Describers, Language Detection |
| **Persistence & Connectors** | PostgreSQL (primary relational & metadata store), Neo4j (vector store), S3-compatible SeaweedFS storage, Microsoft SharePoint |
| **Safety & Governance** | Open Policy Agent (OPA) RBAC (`opa.py`, Rego policy deployed by Compose and Helm), NVIDIA NeMo Guardrails (input, output & prompt injection), Automated PII Redactor, JWT Auth |
| **Observability & Ops** | Docker & Docker Compose, Nginx, OpenTelemetry Collector, Prometheus, Loki, Tempo, Grafana |

---

## Repository Directory Blueprint

```text
ai-enterprise-assistant/
├── client/                     # React + TypeScript + Vite SPA frontend
│   ├── config/                 # Multi-tenant white-label overrides (default, askme, necto)
│   ├── public/                 # Static assets (logo.svg, icon.svg)
│   └── src/
│       ├── api/                # Typed HTTP clients (apps, chat, document, featureFlags, model, usage)
│       ├── components/         # Providers, chat/agent trace sections, and Shadcn/custom UI primitives
│       ├── docs/               # Localized in-app user manuals, privacy policies, and changelogs
│       ├── lib/                # Hooks, token usage forecasting, TypeScript domain types
│       ├── locales/            # Lingui translation catalogs (en, it, zh)
│       └── routes/             # Application pages (ask, chats, documents, login, settings, pages)
├── docker/                     # Container definitions, application stack & observability
│   ├── docker-compose.yml      # Full multi-container orchestration
│   ├── observability/          # OpenTelemetry, Prometheus, Loki, Tempo, and Grafana provisioning/dashboards
│   └── {chat,client,rag,server,services}/  # Service-specific Dockerfiles & DB bootstrap scripts
├── docs/                       # Architectural & operational Markdown documentation
└── server/                     # Python 3.11 backend monorepo
    ├── config/                 # YAML service configs, prompts, guardrails, and secrets templates
    ├── scripts/                # Administrative utilities (create_user)
    ├── src/
    │   ├── api/                # Flask Gateway blueprints (conversation, ingest, login)
    │   ├── domain/             # Knowledge graphs/provenance and core user/domain schemas
    │   ├── features/           # Authentication, chat, evaluation, retrieval, ingestion, and Temporal applications
    │   │   ├── rag/            # Independently runnable chat and knowledge-retrieval apps
    │   │   │   ├── chat/       # Chat API, agents, components, and chat schemas
    │   │   │   └── knowledge/           # Retrieval API routes, dependencies, reranking, and vector logic
    │   │   ├── md_maker/       # Markdown conversion with core parsers, partitioning, memory, and utilities
    │   │   ├── md_ingestor/    # Chunking, embedding, and ingestion core
    │   │   └── temporal/       # Temporal activities, workflows, client, and worker
    │   └── shared/             # Cross-feature connectors, LLMs/models, guardrails, telemetry, and schemas
    └── tests/                  # Automated Pytest unit and integration test suite
```

---

## Quick Start (Local Development)

1. **Configure Environment & Secrets**:
   - Copy `server/config/secrets.env.example` to `server/config/secrets.env` and set database credentials, LLM API keys, JWT secrets, and connector tokens. The same file is used by Docker Compose and local PowerShell-launched services.
2. **Start Infrastructure & Microservices**:
   - Launch backing infrastructure (PostgreSQL, Neo4j, SeaweedFS S3, Temporal, the optional Observability stack) via `docker/docker-compose.yml`.
   - On Windows environments, use `start-dev.ps1` to bootstrap local development services, or start individual FastAPI services using `uv run`.
3. **Initialize Database & Admin User**:
   - Run `docker/server/DB_initialization.py` to create relational tables.
   - From `server/`, run `uv run python -m scripts.create_user --email you@example.com --name "Your Name"` to provision an initial user. The command prompts for the user's password.
4. **Launch Frontend**:
   - Navigate to `client/`, install dependencies (`yarn install`), and run the dev server (`yarn dev`).
