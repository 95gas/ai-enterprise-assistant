# `ai-enterprise-assistant` — Technical Documentation Hub

Welcome to the engineering documentation for **`ai-enterprise-assistant`**, an enterprise-grade Retrieval-Augmented Generation (RAG) and conversational AI platform.

The system combines **hybrid vector retrieval** (dense vector search + full-text search over a Neo4j-backed vector index), an orchestrated set of focused chat specialists, an isolated code runner, **durable ingestion workflows** via Temporal, **multi-modal document ingestion**, **NVIDIA NeMo Guardrails & PII redaction**, and a **white-label React/TypeScript web client**.

---

## Documentation Suite Map

| Document | Scope & Audience |
| :--- | :--- |
| **[System & Microservices Architecture](system_architecture.md)** | High-level topology, service boundaries, data persistence (PostgreSQL, Neo4j, S3, SharePoint), inter-service contracts, and end-to-end request flows. |
| **[Chat Agent and Tools](multi_agent_and_workflows.md)** | Intent routing, web/document/file specialists, Markdown generation, citations, and approval-gated isolated code execution. |
| **[Vector RAG & Document Ingestion Pipeline](hybrid_rag_and_ingestion.md)** | Two-stage ingestion (`md_maker` + `md_ingestor`), multi-modal table/image/slide enrichment, vector and full-text retrieval, and metadata filtering. |
| **[API Reference & Real-Time Streaming](api_and_realtime_spec.md)** | Gateway REST APIs (`/login`, `/general/v0/chats`, `/general/v0/docs`), internal microservice contracts, Socket.IO event protocol, and trace streaming schemas. |
| **[Security, Privacy & Guardrails](security_privacy_guardrails.md)** | Local database authentication, JWT/session management, NVIDIA NeMo Guardrails, automated PII redaction, RBAC document filtering, and secrets management. |
| **[Frontend & White-Label Architecture](frontend_and_whitelabel.md)** | React + Vite + TypeScript client, Shadcn UI components, real-time agent trace visualization, token forecasting, i18n (`en`, `it`, `zh`), and tenant builds (`default`, `askme`, `necto`). |
| **[Deployment, Observability & Testing](deployment_observability_testing.md)** | Docker Compose stack, DB initialization, Temporal workers, OpenTelemetry/Prometheus/Loki/Tempo/Grafana dashboards, and Pytest suite. |
| **[Architecture & Scalability Recommendations](scalability_and_architecture.md)** | Current deployment constraints, a replica-safe target shape, production packaging options, and a phased path to scalable deployment. |

---

## High-Level Technology Stack

| Layer | Technologies & Frameworks |
| :--- | :--- |
| **Frontend Client** | React, TypeScript, Vite, Tailwind CSS, Shadcn/Radix UI, Lingui (`en`, `it`, `zh`), PDF.js, WebSockets |
| **API Gateway & Services** | Python 3.10+, Flask/Flask-SocketIO gateway, FastAPI internal services, Pydantic, `uv` dependency management |
| **Chat Agent & Tooling** | PydanticAI orchestrator and specialists, document/web/file retrieval, Markdown generation, approval-gated code sandbox |
| **Workflow Orchestration** | Temporal (`workflows.py`, `activities.py`, `worker.py`) |
| **Retrieval & Knowledge** | Hybrid vector/full-text search over Neo4j, UUIDv7 `KnowledgeSourceID` Provenance (`provenance.py`), Cross-Encoder/LLM Reranker |
| **Document Processing** | Multi-format Parsers (PDF, Office, Generic), VLM/LLM Image, Slide & Table Describers, Language Detection |
| **Persistence & Connectors** | PostgreSQL (primary relational & metadata store), Neo4j (vector store), S3-compatible SeaweedFS storage, Microsoft SharePoint |
| **Safety & Governance** | Open Policy Agent (OPA) RBAC (`opa.py`, optional `rbac.rego` for a remote OPA server), NVIDIA NeMo Guardrails (input, output & prompt injection), Automated PII Redactor, JWT Auth |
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
├── docker/                     # Container definitions, code sandbox & observability
│   ├── docker-compose.yml      # Full multi-container orchestration
│   ├── observability/          # OpenTelemetry, Prometheus, Loki, Tempo, and Grafana provisioning/dashboards
│   └── {chat,client,rag,server,services}/  # Service-specific Dockerfiles & DB bootstrap scripts
├── docs/                       # Architectural & operational Markdown documentation
└── server/                     # Python 3.10+ backend monorepo
    ├── api/                    # Public Gateway FastAPI routers (conversation, ingest, login)
    ├── config/                 # YAML service configs, prompts, guardrails, and secrets templates
    ├── scripts/                # Admin & migration utilities (create_user, ES-to-Postgres migration)
    ├── src/
    │   ├── common/             # Shared connectors, LLM/Model managers, guardrails, telemetry, schemas
    │   ├── knowledge/          # Vector and Graph knowledge abstractions
    │   ├── schema/             # Core domain Pydantic schemas (user)
    │   ├── services/           # Independent microservices (authentication, chat, md_ingestor, md_maker, rag, temporal)
    │   ├── user/               # User domain management
    │   └── utils/              # Environment and bootstrap helpers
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
