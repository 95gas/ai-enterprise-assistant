# Codebase Structure and Function-Calling Flow

This document is the navigation guide for the repository. It explains the
purpose of the top-level folders, the most important files in each package,
and the normal call paths through the application.

## Repository Map

```text
ai-enterprise-assistant/
├── client/       React, TypeScript, and Vite web application
├── server/       Flask gateway and Python microservices
├── docker/       Container images and Compose infrastructure
├── deploy/       Helm charts and Kubernetes deployment assets
├── docs/         Architecture and operations documentation
├── dataset/      Evaluation examples and benchmark data
└── start-dev.ps1 Windows development-service launcher
```

### Root files

- `README.md`: project overview, architecture summary, setup, test commands,
  and links to detailed documentation.
- `start-dev.ps1`: loads `server/config/secrets.env`, starts selected backend
  services and the frontend in separate workers, and validates required commands.
- `project_task_roadmap.md`: implementation and delivery roadmap.
- `package.json`, `package-lock.json`, and `yarn.lock`: remove or ignore when
  client work is owned by `client/`; the active frontend package is under
  `client/package.json`.
- `.gitignore`, `.gitattributes`, and `.dockerignore`: repository, Git, and
  container file-exclusion rules.

## Frontend: `client/`

The React application is a white-label Vite SPA. It does not read databases or
object storage directly; it calls HTTP APIs exposed by the backend.

- `package.json`: frontend dependencies and scripts.
- `vite.config.ts`: Vite aliases and build configuration.
- `tailwind.config.js` and `components.json`: Tailwind and Shadcn-style component
  configuration.
- `src/main.tsx`: creates the React application, initializes Lingui, PDF.js,
  routing, theme, authentication, Socket.IO, and providers.
- `src/i18n.ts`: activates localization catalogs.
- `src/vite-env.d.ts`: Vite-specific TypeScript declarations.
- `src/routes/`: page-level route definitions and navigation.
  - `App.tsx`: protected application shell and route registration.
  - `AppSidebar.tsx`: primary navigation.
  - `ask/AskPage.tsx`: conversational entry point.
  - `chats/ChatPage.tsx`: active chat screen and streamed response UI.
  - `documents/DocumentPage.tsx`: document management and upload views.
  - `login/LoginPage.tsx`: sign-in flow.
  - `settings/SettingsPage.tsx`: user/model settings.
- `src/api/`: HTTP client modules that call backend endpoints.
  - `chat.ts`: chat creation, invocation, history, and feedback.
  - `document.ts`: upload, retrieval, deletion, and document pages.
  - `apps.ts`: application metadata.
  - `featureFlags.ts`, `model.ts`, and `usage.ts`: feature flags and usage data.
- `src/components/providers/`: application-wide authentication, routing
  protection, Socket.IO, and theme providers.
- `src/components/sections/`: chat-specific UI such as messages, agent traces,
  feedback, token usage, document attachment, and chat controls.
- `src/components/ui/`: reusable Shadcn/Radix primitives and custom data
  tables, dialogs, PDF viewers, dropzones, and typography components.
- `src/lib/hooks/`: authentication, feature flags, Socket.IO, theme, and mobile
  hooks.
- `src/lib/types/`: TypeScript types shared by API and UI modules.
- `src/lib/tokens/forecast.ts`: token usage forecasting.
- `src/locales/`: Lingui translation catalogs.
- `src/docs/`: in-app manuals and policy/change-log content.
- `public/` and `src/config/`: static assets and tenant-specific white-label
  overrides.

### Frontend call flow

1. `main.tsx` builds providers and the React Router.
2. A route imports an API module from `src/api/`.
3. The API module performs an HTTP or Socket.IO request.
4. Providers/hooks store authentication and live event state.
5. Route and section components render API results and streamed events.

## Backend: `server/`

The backend is split into public gateway code, domain concepts, runnable
feature applications, and reusable shared infrastructure.

### `server/app.py`

This is the legacy/compatibility Flask-SocketIO application and the external
gateway for existing browser routes. `create_app()` configures Flask, CORS,
authentication, telemetry, guardrails, Socket.IO, error handlers, and Blueprints.
The blueprints live in `src/api/`. The module also initializes the configured
main RAG agent and starts Socket.IO when executed directly.

### `server/config/`

Configuration and environment files:

- `settings.py`: Pydantic-backed settings loader for system and model settings.
- `system.yaml`: ports, origins, theme, worker/device settings, and storage structure.
- `chat.yaml`: chat history, web search, attachment limits, agent model settings,
  skill selections, and guardrail configuration. Chat-agent system prompts live in
  `features/rag/chat/agents/skills/` rather than inline YAML.
- `models.yaml`: providers and model assignments.
- `ingestion.yaml`: chunking and ingestion limits.
- `evaluation.yaml`: evaluators, metrics, datasets, and storage.
- `users.yaml`: default user limits and group mappings.
- `opa/rbac.rego`: Rego policy source used by Compose and mirrored into the Helm chart (with a sync test).
- `logger_config.yaml`: Python/Uvicorn logging configuration.
- `secrets.env.example`: secret/key template. `secrets.env` is local and excluded
  from version control.

### `server/scripts/`

- `create_user.py`: creates or updates a PostgreSQL user, password, groups, and
  upload permissions.
- `__init__.py`: makes the scripts directory importable as a Python package.

### `server/src/api/`

Flask gateway route modules:

- `login.py`: login/logout/user session endpoints and Flask-Login setup.
- `conversation.py`: chat creation, retrieval, persistence, cancellation,
  streaming, feedback, approval, token usage, user preferences, and Google
  Workspace OAuth/account routes.
- `ingest.py`: upload parsing/storage, document processing, deletion, listing,
  bucket listing, and page retrieval routes.
- `__init__.py`: package marker.

These routes call repositories, agents, Temporal clients, and shared services.
They are registered on the Flask app in `server/app.py`.

### `server/src/domain/`

Framework-independent domain concepts shared across features.

- `knowledge/base.py`: abstract knowledge-manager interface.
- `knowledge/nodes.py`: text, image, index, query, score, and metadata node types.
- `knowledge/provenance.py`: UUIDv7 provenance generation, validation, and
  provenance records/tracking.
- `knowledge/vector/manager.py`: Neo4j-backed implementation of knowledge storage
  and vector operations.
- `schema/user.py`: user and permission Pydantic models.
- `__init__.py` files mark domain packages.

### `server/src/features/`

Runnable application areas. Each feature owns its HTTP entry point and
feature-specific orchestration.

#### Authentication

Directory: `features/authentication/`

- `app.py`: FastAPI login, current-user, token-verification, authorization, and
  health endpoints.
- `manager.py`: coordinates credential lookup and authentication.
- `database.py`: PostgreSQL-backed authentication operations.
- `hashing.py`: password hashing and verification.
- `jwt_manager.py`: JWT creation and validation.
- `client.py`: FastAPI dependency used by sibling services to verify bearer
  users.
- `opa.py`: remote OPA client and fail-closed RBAC decisions.
- `errors.py`: authentication-specific exceptions.

Typical flow: route dependency `require_user` -> auth client/JWT -> user repository
or local auth service -> OPA action check where authorization is required.

#### RAG applications

The `features/rag/` package groups two independently runnable FastAPI
applications; the shared parent does not combine their lifecycles or deployment.

##### Chat

Directory: `features/rag/chat/`

- `app.py`: configures the FastAPI application and lifespan, then registers the
  API routers.
- `api/routes/`: authentication, chat CRUD/invocation/feedback, HITL, and
  health/service-information endpoints.
- `api/schemas.py`, `api/common.py`, and `api/dependencies.py`: request models,
  shared API settings/logging, and access to app-scoped resources.
- `core/service.py`: validates requests and files, runs the orchestrator,
  applies output guardrails, and persists generated files.
- `core/chat_history.py`: bounded chat context/history management.
- `agents/`: injected orchestration and focused chat specialists.
  - `orchestrator.py`: plans intent, invokes specialists, and synthesizes results.
  - `planner.py`, `specialists.py`, and `synthesizer.py`: task planning,
    specialized work, and final-answer generation.
  - `smolagents_code_agent.py`: OpenRouter-backed smolagents CodeAgent using
    DockerExecutor and chat-scoped approval.
  - `skills/`: standard `SKILL.md` prompt/metadata definitions, the cached skill
    registry, and the intent router's few-shot reference examples.
- `tools/`: chat attachment parsing, document/web search, the smolagents SearXNG
  adapter, and `google_workspace.py` (encrypted per-user grant handling, MCP subprocess
  lifecycle, full tool discovery, and HITL policy checks).
- `shared/agent_runtime/`: execution context, streaming events, and the LLM
  factory with centralized token usage recording.
- `shared/hitl/`: human approval gate with pluggable persistence.
- `schemas/schemas.py`: chat sources, response metadata, progress, and Pydantic
  response models.

Typical flow: `api/routes/chats.py` -> `ChatService` -> `OrchestratorAgent` ->
planner -> specialists and chat tools -> synthesizer -> stream events back to
the client.

##### Knowledge Retrieval

Directory: `features/rag/knowledge/`

- `api/app.py`: FastAPI setup, lifespan, health routes, and route registration.
  `app.py` at the package root remains a compatibility entry point.
- `api/routes/`: separate document, retrieval, and ingestion endpoint groups.
- `api/common.py` and `api/dependencies.py`: shared API helpers and app-scoped
  access to initialized knowledge dependencies.
- `dependencies.py`: constructs and provides the shared database, storage,
  model, and vector-retrieval components through `get_main_agent()`.
- `retrieval/`: retrieval implementation and supporting components.
  - `retriever.py`: executes vector and full-text searches, applies filters, maps
    records into domain nodes, and runs configured postprocessors.
  - `ports.py`: retrieval protocol used by chat tools to avoid depending on the
    concrete Neo4j retriever.
  - `filters.py`: builds parameterized Neo4j filters for visibility groups,
    selected documents, pages, chunks, and exclusions.
  - `vector_retrieval.py` and `base.py`: initialize the Neo4j-backed vector
    manager and its retrieval base.
  - `reranker.py`: reranks retrieved passages using configured providers.

Typical retrieval flow: chat or API request -> OPA/filter constraints ->
`CustomRetriever` -> `VectorKnowledgeRetrieval`/Neo4j -> `Reranker` -> sources passed to
answer synthesis.

#### Markdown Maker

Directory: `features/md_maker/`

- `app.py`: MD Maker FastAPI/microservice endpoints and background task adapter.
- `schemas/schemas.py`: input/output and description models.
- `core/partitioner.py`: partitions extracted elements into headings, text,
  tables, figures, and slides.
- `core/parser/`: format-specific extraction.
  - `pdf.py`: PDF text/layout, image handling, and OCR support.
  - `office.py`: DOCX, PPTX, XLSX, and slide-description support.
  - `generic.py`: text, Markdown, CSV, HTML, and generic file extraction.
- `core/memory/`: intermediate state and Markdown validation.
- `core/utils/language_detector.py`: document language detection.
- `core/prompts/`: prompt templates used by this feature.

Typical flow: HTTP task from Temporal/activity -> `MdMaker` ->
`FilePartitioner`/format helper -> table, image, slide, and language enrichment
-> memory validation -> Markdown result.

#### Markdown Ingestor

Directory: `features/md_ingestor/`

- `app.py`: FastAPI/microservice entry point for chunk, embed, index, and delete
  tasks.
- `schemas/schemas.py`: ingestion request and result models.
- `core/chunker.py`: heading-aware Markdown splitting and chunk metadata.
- `core/embedder.py`: embedding generation and token/model interactions.
- `core/ingestor.py`: writes Markdown/S3 artifacts and Neo4j chunks/vectors.

Typical flow: ingestion task -> `DocIngestor` -> `FileChunker` -> `Embedder`
-> Neo4j and S3 writes -> task status/result.

#### Temporal

Directory: `features/temporal/`

- `workflows.py`: document ingestion, batch deletion, extraction, and evaluation
  workflow definitions.
- `activities.py`: HTTP submission/polling activities for extraction, ingestion,
  deletion, and evaluation.
- `client.py`: Temporal workflow client used by REST services.
- `worker.py`: starts the worker and registers document activities/workflows.
- `config.py`: shared Temporal enablement flag.

Typical flow: knowledge-retrieval API -> `TemporalMicroserviceClient` ->
workflow -> activity -> MD Maker or MD Ingestor HTTP task -> Redis status polling
-> workflow result.

#### Evaluation

Directory: `features/evaluation/`

- `app.py`: benchmark and result FastAPI endpoints.
- `schemas.py`: datasets, metric/run/report Pydantic and enum models.
- `benchmark_runner.py`: combines configured evaluator runs.
- `dataset_loader.py`: loads local or configured evaluation datasets.
- `ragas_evaluator.py`: Ragas metric execution.
- `nemo_evaluator.py`: optional NeMo evaluator client.
- `storage.py`: JSON or PostgreSQL evaluation result storage.

### `server/src/shared/`

Cross-feature infrastructure. Features may depend on `shared`, but `shared`
should not contain feature-specific business flows.

- `connectors/postgres/`: SQLAlchemy models and repositories for users, chats,
  per-message ratings, and token usage.
- `connectors/neo4j/manager.py`: Neo4j session/query and graph operations.
- `connectors/s3/manager.py`: SeaweedFS/S3 bucket and object operations.
- `llm/manager.py`: provider-independent LLM call orchestration.
- `models/manager.py`: provider/model initialization.
- `models/messages.py`: normalized chat role, text, and image message types.
- `models/pydantic_ai_adapter.py`: provider/model and message adapters.
- `models/tokenizer.py`: token counting strategies.
- `document_processing/`: format-neutral table, image, schema, storage, and
  document-processing LLM helpers.
- `microservices/base.py`: generic task submission/status HTTP service base.
- `microservices/schemas.py`: task request/result Pydantic models.
- `privacy/pii_redactor.py`: PII detection/redaction helpers.
- `privacy/nemo_guardrails.py`: input/output/prompt-injection guardrail service.
- `logging/logger.py` and `logging/config.py`: application logging and log paths.
- `telemetry.py`: OpenTelemetry and Prometheus configuration.
- `realtime.py`: Redis URL and cross-process document-progress event emission.
- `prompt_manager.py` / `prompt_template.py`: prompt loading and variable
  interpolation.
- `schema/documents.py`: shared document-processing Pydantic models.
- `utils/validator.py`: uploaded-file validation and storage helpers.
- `utils/utils.py` and `utils/storage.py`: generic file conversion and storage
  utilities.
- `errors.py`: shared processing exceptions.

### `server/tests/`

Pytest unit and integration coverage for import structure, authentication,
guardrails, PII redaction, chat orchestration and cancellation, retriever filters,
PostgreSQL repositories, Temporal configuration, microservices, document
parsing, telemetry, and evaluation. Tests should import modules by their current
`src.features`, `src.shared`, `src.domain`, or `src.api` package path.

## Infrastructure: `docker/`

- `docker-compose.yml`: full application topology and backing services.
- `docker-compose.lowmem.yml`: memory-reduced override.
- `chat/Dockerfile`: chat microservice image.
- `server/Dockerfile`: gateway image.
- `rag/Dockerfile`: knowledge-retrieval image.
- `services/Dockerfile`: MD Maker, MD Ingestor, authentication, and Temporal.
- `server/DB_initialization.py`: PostgreSQL database initialization.
- `observability/`: OpenTelemetry, Prometheus, Loki, Tempo, and Grafana configs.
- `searxng/`: web-search settings.

Docker Compose starts backing infrastructure and application entry points. It
also supplies environment variables and volumes to the services.

## Deployment: `deploy/`

- `helm/ai-enterprise-assistant/`: Helm chart for Kubernetes deployment.
  Values select container images, ports, probes, environment variables,
  persistent/storage configuration, and resource settings.

## Documentation: `docs/`

- `README.md`: documentation suite index and repository blueprint.
- `codebase_structure.md`: this folder/file and call-flow navigation guide.
- `system_architecture.md`: topology and service boundaries.
- `multi_agent_and_workflows.md`: specialists and workflow behavior.
- `hybrid_rag_and_ingestion.md`: retrieval and ingestion pipeline.
- `api_and_realtime_spec.md`: gateway and Socket.IO contracts.
- `security_privacy_guardrails.md`: privacy, authentication, and policy controls.
- `frontend_and_whitelabel.md`: React and tenant build structure.
- `deployment_observability_testing.md`: operations and test setup.
- `production_deployment.md`: Kubernetes/managed infrastructure deployment.
- `scalability_and_architecture.md`: target scale and production gaps.

## Main Call Flows

### Chat flow

```text
React route/component
  -> client/src/api/chat.ts
  -> Flask gateway src/api/conversation.py or FastAPI chat app.py
  -> authentication dependency
  -> ChatRepo / TokenRepo / ChatService
  -> OrchestratorAgent
  -> IntentPlanner -> specialist agents and chat tools
  -> KnowledgeRetriever / web/file/code specialists
  -> AnswerSynthesizer
  -> answer/progress events
  -> HTTP JSON or Flask-SocketIO stream
  -> React chat/agent trace components
```

The gateway can call the chat feature directly, while the standalone chat
service also provides HTTP endpoints for distributed deployments.

### Document upload and ingestion flow

```text
DocumentPage / UploadDocumentsCard
  -> client/src/api/document.ts
  -> Gateway ingest.py or rag/knowledge/api/app.py
  -> validate/store uploaded file
  -> TemporalMicroserviceClient
  -> DocumentIngestionWorkflow
  -> extract_document_activity
  -> MD Maker / FilePartitioner / parsers
  -> ingest_document_activity
  -> MD Ingestor / FileChunker / Embedder / DocIngestor
  -> Neo4j index + S3 Markdown/artifacts
  -> Redis task/status progress
  -> Socket.IO docs-progress event
  -> workflow/HTTP result
  -> React document page
```

### Document retrieval flow

```text
Chat request
  -> ChatService / DocSearchTool
  -> OPA document permissions
  -> KnowledgeRetrieval filters/retriever
  -> Neo4j vector/full-text search
  -> reranker
  -> ranked sources
  -> answer-generation agent
  -> provenance-bearing chat response
```

### Authentication flow

```text
LoginPage or protected route
  -> API client
  -> Flask login.py or authentication/app.py
  -> AuthService/DBAuthService
  -> password hashing and PostgreSQL user lookup
  -> JWT or Flask session
  -> require_user dependency
  -> OPA/RBAC permission check
  -> protected route/service
```
