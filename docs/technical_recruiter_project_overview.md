# AskMe Enterprise Assistant — Technical Project Overview

> **Audience:** technical recruiters and engineering interviewers  
> **Purpose:** explain the product, architecture, engineering decisions, and areas to explore in a technical discussion.

## Executive summary

**AskMe Enterprise Assistant** is a multi-service AI knowledge platform for enterprise teams. It combines conversational AI with permission-aware document retrieval, ingestion of business files, optional web and workspace tools, and a web application for users to interact with those capabilities.

The project is more than a chat UI wrapped around an LLM. It brings together model orchestration, retrieval and citations, data processing workflows, authorization, human approvals, realtime updates, evaluation, and containerized deployment. Its architecture is organized around independently deployable Python services and a React/TypeScript frontend.

## The problem it addresses

Enterprise assistants need to answer questions using company information without treating every user, document, or tool as equally accessible. They also need to handle documents that were not originally prepared for an AI search index, give users useful feedback while long tasks run, and keep potentially consequential actions under human control.

AskMe addresses these concerns through:

- **Permission-aware RAG:** retrieve relevant passages while applying user and document visibility rules.
- **A document processing pipeline:** convert heterogeneous files to structured Markdown, create chunks and embeddings, and index them for later retrieval.
- **Tool-using chat orchestration:** select only the specialists needed for a request, such as document search, web search, file analysis, or an optional integration.
- **Observable interaction:** stream answer text and progress events to the browser, with citations and execution details.
- **Safety controls:** enforce authorization, run input/output checks, and require approval for configured sensitive actions.

## What a user can do

Depending on their account, group membership, deployment configuration, and enabled integrations, a user can:

1. Ask questions in a conversational interface and receive answers based on available knowledge.
2. Upload supported documents for conversion and indexing, then receive progress updates while processing runs.
3. Use group-scoped document search and inspect cited sources.
4. Enable web research, analyze chat attachments, or request generated Markdown files where those tools are allowed.
5. Connect Google Workspace or a per-user local filesystem agent when the deployment and user have configured them.
6. Review and approve or reject actions that are gated for human approval.
7. Inspect message usage and agent progress, and submit feedback on assistant responses.

The product includes a React web client with English, Italian, and Chinese localization support and tenant-specific branding configurations.

## Architecture at a glance

```mermaid
flowchart LR
    UI[React / TypeScript client] --> CHAT[Chat service]
    UI --> KNOWLEDGE[Knowledge service]
    UI --> RT[Realtime service]

    CHAT --> AUTH[Auth service]
    CHAT --> PG[(PostgreSQL)]
    CHAT --> NEO[(Neo4j retrieval)]
    CHAT --> REDIS[(Redis)]

    KNOWLEDGE --> TEMP[Temporal workflows]
    TEMP --> MAKER[Markdown maker]
    TEMP --> INGEST[Markdown ingestor]
    MAKER --> S3[(S3-compatible storage)]
    INGEST --> S3
    INGEST --> NEO

    CHAT -. chat events .-> REDIS
    KNOWLEDGE -. document events .-> REDIS
    INGEST -. progress events .-> REDIS
    REDIS --> RT

    CHAT <-->|authenticated outbound WebSocket| LOCAL[Per-user filesystem agent]
```

The client talks to the service that owns each API domain. Browser realtime connections terminate at the dedicated realtime service; backend services publish events through Redis rather than owning browser sockets themselves.

### Main services and responsibilities

| Component | Responsibility |
| --- | --- |
| `client/` | React, TypeScript, Vite, and Tailwind application; chat, document, settings, approval, and usage interfaces. |
| `services/auth-service/` | Authentication, JWT identity, and authorization decisions exposed through OPA integration. |
| `services/chat-service/` | Chat API, agent orchestration, guardrails, tool execution, approvals, and model usage tracking. |
| `services/knowledge-service/` | Document APIs, retrieval, permission filters, and ingestion workflow submission. |
| `services/realtime-service/` | Authenticated Socket.IO connections and Redis-backed event delivery. |
| `services/md-maker/` | Extraction and conversion of supported files into normalized Markdown. |
| `services/md-ingestor/` | Structure-aware chunking, embeddings, indexing, and document deletion. |
| `services/temporal-worker/` | Durable orchestration of extraction, ingestion, deletion, and evaluation activities. |
| `services/evaluation/` | RAG and model evaluation endpoints using Ragas and NeMo Evaluator. |
| `services/local-filesystem-agent/` | Optional user-side filesystem bridge with a bounded mounted-folder scope. |

Python services have their own project configuration and lockfile. Shared domain and infrastructure code lives under `packages/common/`.

## A chat request, end to end

1. **Authenticate and authorize.** The request is associated with an authenticated user. The application checks access to tools; document visibility is also enforced in the retrieval path. OPA policy decisions fail closed when the policy service is unavailable.
2. **Apply input controls and prepare context.** The chat pipeline checks the input, loads conversation history, validates attachments, and prepares the allowed tool set and model clients.
3. **Plan the work.** A typed intent router chooses from actions actually available to that user and turn. A greeting can take a deterministic fast path and skip the routing model.
4. **Execute specialists.** The orchestrator calls only the selected specialists. Independent work can run concurrently. A failed or empty search has at most one bounded recovery pass; the design is plan-then-execute rather than an unbounded agent loop.
5. **Synthesize the answer.** A separate tool-free answer synthesizer combines results and citations, and streams the answer text. It can use a fallback based on specialist findings if the model returns no usable text.
6. **Publish progress and persist usage.** Agent progress and answer updates are sent to the frontend, while model token usage is recorded with its model/provider label. The final chat response includes source and message metadata.

The browser receives user-facing progress and answer content, not private chain-of-thought. The frontend's trace view shows concise tool/activity summaries and elapsed durations.

## Retrieval and document ingestion

### Ingestion

The document flow separates conversion from indexing:

1. `md-maker` extracts text and structure from PDFs, Office formats, HTML, images, and other supported inputs. Depending on file content and configuration, it can enrich tables, images, and slides with model-generated descriptions.
2. Extracted Markdown is stored in S3-compatible object storage.
3. `md-ingestor` chunks Markdown with awareness of headings, code fences, and table boundaries, then creates embeddings and indexes chunks in Neo4j.
4. Temporal coordinates the workflow and retains workflow history so work can be retried after worker interruptions.

The ingestion UI receives stage-level events such as extraction, chunking, embedding, indexing, completion, or failure. Individual document cancellation is supported, with cleanup for cancellation races around indexing.

### Retrieval

The retrieval implementation combines **dense vector search and full-text search**, fuses result rankings using Reciprocal Rank Fusion, applies visibility filters, and can apply a relative score threshold and configured reranking. Retrieved sources retain provenance used to connect answers back to documents and pages.

This approach balances semantic matching with exact keyword matches. Applying access filters to retrieval is a core requirement, not just a UI feature: document groups and policy permissions constrain which passages are eligible for an answer.

## Agent and integration design

Agent responsibilities and model settings are separated. The router selects from available actions; specialists handle focused tasks; synthesis produces the final user-facing response. Model configuration can vary by role, including provider, model, temperature, token budget, and reasoning configuration.

Available capabilities include document research, web research through SearXNG, attachment reading, Markdown generation, and a Docker-backed code specialist. Google Workspace and local filesystem tools are optional integrations, not assumed to be enabled for every user.

Sensitive operations use human-in-the-loop controls. Workspace content reads and mutations are gated according to configured policy, and filesystem mutation actions use approval gates and recheck the user's saved path grants at the local agent boundary. Code-agent tasks require explicit approval and run through a Docker executor rather than directly on the chat service host.

## Security and privacy engineering

Security controls are applied across service boundaries:

- **Identity:** authenticated APIs and realtime connections use the application's verified user identity.
- **Authorization:** OPA decisions control tool actions; group-based visibility controls document retrieval. Missing or unavailable policy decisions do not silently grant access.
- **Scoped integrations:** Workspace credentials are handled for the connected user. The local filesystem agent exposes only its configured mounted root and validates the user's saved grants.
- **Human approval:** configured sensitive tool actions pause for explicit approval or rejection.
- **Guardrails:** when enabled, input and output checks are part of the chat pipeline. The application-level input checks target common prompt-injection attempts such as requests to ignore prior instructions, reveal hidden/system prompts, or bypass safety controls. The configured Llama Guard rails classify both user input and assistant output against categories including violent and other crimes, sexual exploitation, defamation, specialized medical advice, privacy/PII, IP violations, weapons, hate, self-harm, sexual content, and cyberattacks/malware. The intent is to block unsafe requests or responses, not to prove that an answer is factually correct. The prompts explicitly allow ordinary questions about authorized enterprise documents; document access control remains responsible for deciding which records a user may retrieve. See the [guardrail implementation](../packages/common/src/shared/privacy/nemo_guardrails.py), [chat guardrail configuration](../services/chat-service/config/chat.yaml), and [security guide](security_privacy_guardrails.md#programmable-ai-safety-with-nvidia-nemo-guardrails).
- **PII masking/redaction:** the shared [Presidio redactor](../packages/common/src/shared/privacy/pii_redactor.py) replaces detected entities with a configurable marker (default `[PII REDACTED]`). Its entity list covers person names and identifiers such as email addresses, phone numbers, payment/bank identifiers, IP addresses, and several country-specific IDs. In the document path, chunk text and table text are redacted before embedding/indexing ([ingestor chunker](../services/md-ingestor/src/core/chunker.py)); retrieved document-source excerpts are redacted before use/display ([chat pipeline](../services/chat-service/src/core/service.py)), and attachment metadata is passed through response redaction. The [security guide's PII section](security_privacy_guardrails.md#automated-pii-redaction) documents those boundaries. This is selective masking, not blanket anonymization: ordinary chat questions, conversation history, and generated answer text are not generally masked by this layer. Detection depends on the configured Presidio recognizers being available, so deployments should validate redaction setup and test representative data rather than assume every identifier will be detected.
- **Data minimization:** chat upload bytes are processed for the turn and are not persisted as original chat-upload files; bounded attachment metadata may be stored with the conversation.
- **Sandboxing:** generated code uses a Docker execution boundary with resource and capability restrictions. Production use requires a dedicated/restricted Docker daemon and validated network controls.

Masking, guardrails, and authorization address different risks: redaction reduces exposure of detected identifiers in selected text paths; guardrails screen for injection and unsafe content; authorization determines whether a user can access a document or invoke a tool. None is a substitute for the others. NeMo Guardrails are runtime-configurable (`NEMO_GUARDRAILS_ENABLED`; the Compose configuration defaults it on). The development configuration omits NeMo's in-process GPT-2 jailbreak heuristic to avoid blocking the event loop, while retaining the application pattern checks and Llama Guard flows when guardrails are enabled. These are application-level controls; production deployments still need to supply appropriate secrets management, network policy, service identity, backups, and infrastructure hardening.

## Technology choices

| Area | Technologies / patterns |
| --- | --- |
| Frontend | React, TypeScript, Vite, Tailwind CSS, Radix/Shadcn UI, Socket.IO client, Lingui localization. |
| APIs and workers | Python 3.11, FastAPI, independently locked service environments, asynchronous execution. |
| LLM integration | PydanticAI-based agent construction with configurable model/provider settings; OpenRouter is used in the default development setup. |
| Retrieval | Neo4j vector and full-text search, dense embeddings, Reciprocal Rank Fusion, optional reranking. |
| Relational data | PostgreSQL for accounts, chats, feedback, and token usage. |
| Object storage | S3-compatible storage for uploaded sources, normalized Markdown, and artifacts. |
| Realtime and short-lived coordination | Redis and Socket.IO. |
| Durable orchestration | Temporal workflows and activity workers. |
| Authorization | OPA/Rego policy decisions and group-scoped document visibility. |
| Deployment | Docker Compose for development; Helm/Kubernetes for application deployment. |
| Observability | Prometheus metrics, OpenTelemetry logs/traces, Grafana dashboards, Loki, and Tempo in the optional local observability stack. |
| Evaluation | Ragas and NeMo Evaluator workflows. |

## Latency, reliability, and observability

The project addresses perceived and operational latency in several ways:

- Answer text and agent progress are streamed as work proceeds.
- Independent specialists can run concurrently instead of serially.
- The orchestration design bounds search retries and avoids unnecessary model hops for small search result sets.
- Chat logs contain stage-level timings, including setup, first pipeline event, first answer chunk, model stages, output checks, and total duration.
- Document and evaluation work use Temporal workflows so orchestration can survive worker interruptions and retry activities.
- Services and Temporal workers can be scaled independently, with monitoring guidance for latency, errors, resource usage, queue depth, and task duration.

The repository documents operational work still needed for production, including load testing, production Temporal operations, production-like database migration rehearsals, and worker autoscaling based on queue depth. These are deployment/readiness considerations rather than claims that every production control is already automated.

## Testing and evaluation

The repository includes service-owned test suites and locked environments, shared package tests, OPA policy tests, and a Python service test helper. The documentation calls for explicit fixtures or mocks when tests depend on databases, network services, credentials, or meaningful external inputs.

Evaluation is an **offline benchmark workflow**, not an automatic quality score attached to every live conversation. The evaluator's [`EvalSample` schema](../services/evaluation/evaluation/schemas.py) includes a question, generated answer, retrieved contexts, and optional reference answer (`ground_truth`); this allows the system to inspect both answer quality and retrieval quality. The Ragas and NeMo evaluation runs can execute concurrently, and longer evaluation requests can use Temporal-backed asynchronous workflows.

### RAG quality metrics (Ragas)

The default Ragas configuration runs four scores, averaged across the evaluation samples:

| Metric | What it checks | Why it matters here |
| --- | --- | --- |
| **Faithfulness** | Whether claims in the generated answer are supported by the retrieved context. | Helps detect answers that add unsupported claims or drift beyond the evidence supplied to the model. |
| **Answer relevancy** | Whether the answer actually addresses the user's question. | A grounded answer can still be evasive, incomplete, or focused on the wrong question. |
| **Context precision** | How much of the retrieved context is relevant to the question/reference. | Indicates whether retrieval is bringing useful passages near the top instead of adding distracting chunks. |
| **Context recall** | Whether the retrieved context covers the information needed by the reference answer. | Helps detect retrieval misses: the model cannot reliably answer from evidence that was never retrieved. |

Together, these separate common RAG failure modes: retrieving the wrong material, omitting needed evidence, producing an irrelevant answer, or making claims unsupported by context. The configured default metrics are in [`evaluation.yaml`](../services/evaluation/config/evaluation.yaml); the Ragas adapter maps samples into question/answer/context/reference fields in [`ragas_evaluator.py`](../services/evaluation/evaluation/ragas_evaluator.py). These are evaluator scores, not guarantees; they depend on the dataset, reference quality, and evaluator/model behavior.

### Model/task benchmarks (NeMo Evaluator)

The configured NeMo runs include:

- **`custom_qa` (`qa` task):** sends each evaluation question, reference answer, model answer, and retrieved context to the external evaluator. This provides a task-oriented check on the app's question-answering samples.
- **`mmlu` (`mmlu` task, five-shot):** a broader multiple-choice knowledge benchmark, useful for comparing general model capability beyond the project's retrieval-specific questions.

The exact metric names and scores returned by these tasks come from the configured NeMo Evaluator service; the application records its numeric task metrics rather than hard-coding one universal NeMo score. See the [benchmark configuration](../services/evaluation/config/evaluation.yaml) and [NeMo client](../services/evaluation/evaluation/nemo_evaluator.py).

### Tool-routing regression checks

Separately, [`evaluate_tool_selection.py`](../scripts/evaluate_tool_selection.py) runs a golden set against the live intent planner. The set covers greetings/self-contained questions, document-only and web-only requests, hybrid requests, attachments, and cases where a tool is unavailable. For each turn it computes **precision, recall, and F1** over the selected specialist set, plus exact-set accuracy (the sample is counted correct only when its F1 is 1.0). Precision matters because unnecessary tools add latency and can introduce irrelevant evidence; recall matters because a missed required tool can make the answer incomplete or wrong. This evaluation also checks that unavailable tools are not selected.

### Regression handling and limits

The full benchmark runner compares a completed run with the previous completed run for the same backend and flags metric drops larger than **0.05** (five points on the 0–1 score scale) in [`benchmark_runner.py`](../services/evaluation/evaluation/benchmark_runner.py). This is a regression signal for review, not a statistical significance test. The checked-in default RAG dataset is a small smoke/regression set, so credible quality conclusions require a larger, representative, reviewed dataset and repeatable model/configuration settings. Evaluation results should be interpreted alongside human review, safety tests, authorization tests, and operational metrics—not as proof of accuracy, safety, or compliance.

## Deployment and operations

Docker Compose is the documented local development path. It assembles service images, starts the application dependencies, and can optionally run the observability stack. Production application packaging is provided by a Helm chart.

Production data and workflow dependencies—such as PostgreSQL, Redis, Neo4j, object storage, and Temporal—are expected to be managed separately from the application chart. The chart configures application workloads, probes, ingress, resources, and services, while operations teams remain responsible for dependency capacity, backups, security, and recovery plans.

## Why this project is a useful engineering showcase

This project gives interviewers several concrete engineering topics to explore:

1. **System design:** service boundaries, polyglot persistence, workflow orchestration, and realtime event routing.
2. **Applied AI:** typed routing, specialist orchestration, retrieval, citations, model configuration, and evaluation.
3. **Enterprise security:** authorization at tool and retrieval boundaries, identity propagation, approval gates, and sandbox design.
4. **Reliability:** durable workflows, retries, cancellation, idempotency requirements, health probes, and operational recovery.
5. **Full-stack delivery:** a realtime TypeScript client backed by independently deployable APIs and workers.
6. **Engineering tradeoffs:** when to parallelize, how to bound agent behavior, why to keep synthesis tool-free, and how to make progress visible without exposing private reasoning.

## Suggested recruiter conversation

Use this as a concise introduction, adapting it to match your actual role and contributions:

> “I worked on an enterprise assistant platform that combines permission-aware RAG with multi-agent chat and durable document processing. The system converts business documents into searchable Markdown and Neo4j indexes, then routes each chat request to only the tools the current user is allowed to use. Independent specialist work can run concurrently, answers and progress stream to the UI, and longer ingestion jobs are coordinated through Temporal. I’m especially interested in discussing the boundaries between retrieval, authorization, orchestration, and operational reliability.”

For a deeper discussion, choose one or two areas you personally implemented and be ready to describe the code path, tests, alternatives considered, and tradeoffs. Avoid presenting the entire repository as individual work unless that accurately reflects your contribution.

## Useful repository reading

- [Main README and local development](../README.md)
- [System architecture](system_architecture.md)
- [Multi-agent orchestration](multi_agent_and_workflows.md)
- [Hybrid RAG and ingestion](hybrid_rag_and_ingestion.md)
- [Security and privacy guardrails](security_privacy_guardrails.md)
- [Permissions and groups](permissions_and_groups.md)
- [API and realtime protocol](api_and_realtime_spec.md)
- [Deployment, observability, and testing](deployment_observability_testing.md)
- [Scalability and architecture](scalability_and_architecture.md)
- [Production deployment](production_deployment.md)
