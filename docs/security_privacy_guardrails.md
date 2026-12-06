# Security, Privacy, PII Redaction & Guardrails

`ai-enterprise-assistant` is built for regulated enterprise environments where data confidentiality, prompt injection defense, and strict access controls are mandatory. Security controls are enforced across four concentric layers.

---

## Defense-in-Depth Architecture

```mermaid
flowchart TD
    Req["Incoming User Request"] --> Auth["Layer 1: Identity & Auth<br/>(Database + Flask Session / JWT)"]
    Auth --> InGuard["Input Guardrails<br/>(NVIDIA NeMo Guardrails)"]
    InGuard --> Agents["Multi-Agent & LLM Execution"]
    Agents --> OutGuard["Output Guardrails<br/>(Hallucination & Policy Check)"]
    OutGuard --> Resp["Response to Client"]
    Docs["Uploaded document pages"] --> PII["PII Redaction<br/>(document chunk text)"]
    PII --> Chunks["Chunking, embeddings & indexing"]
    Logs["Application logs"] --> LogPII["PII Redaction"]
```

---

## 1. Identity & Authentication (`services/auth-service/src/`)

- **Local Database Authentication**:
  - The chat service issues an HttpOnly access-token cookie after delegating login to auth-service; chat and knowledge APIs verify the token through auth-service.
  - Password verification and user lookup are implemented by `services/auth-service/src/`.
  - The standalone Authentication FastAPI service can also verify PostgreSQL users and issue bearer JWTs.
- **JWT Session Management (`jwt_manager.py`)**:
  - The standalone service issues signed bearer tokens containing the user identity and configured claims.
  - Session lifetime and token-expiration settings are configured through the shared application configuration and environment.

---

## 2. Automated PII Redaction (`packages/common/src/shared/privacy/pii_redactor.py`)

`pii_redactor.py` masks PII in document chunk text before embedding and indexing, in retrieved document-source excerpts (including previously saved conversations), and in application logs before they are written or displayed. Table source text is masked before table-description generation. Chunk metadata such as filenames and source-location indexes is preserved.

- **Detected Entities**: Email addresses, phone numbers, Social Security / national ID numbers, credit card numbers, IP addresses, and custom enterprise identifiers.
- **Redaction Strategy**: Replaces detected sensitive spans with the configured replacement text (by default, `[PII REDACTED]`).
- **Chat content**: Chat questions, conversation history, generated answers, and chat titles are not masked by this layer. Guardrails and access controls continue to apply independently.
- **Chat attachment summaries**: Attachment metadata returned by the chat service is passed through response PII redaction before the client saves it with the user message. Chat upload bytes are request-scoped and are not retained in chat storage; knowledge-base document uploads have separate persistence rules.
- **Verification**: PII redaction is implemented in shared code at
  `packages/common/src/shared/privacy/pii_redactor.py`.

---

## 3. Programmable AI Safety with NVIDIA NeMo Guardrails (`packages/common/src/shared/privacy/nemo_guardrails.py`)

The platform integrates **NVIDIA NeMo Guardrails**, configured in `services/chat-service/config/chat.yaml` under `guardrail.llm` and `guardrail.rails`:

- **Input Rails**:
  - **Application prompt-injection checks**: `NemoGuardrailsService.check_input` applies deterministic pattern checks before invoking NeMo.
  - **Llama Guard**: The configured `meta-llama/llama-guard-4-12b` input flow screens requests against the configured safety categories.
  - **Access-controlled document lookups**: Ordinary requests for facts in enterprise documents (including contracts or documents mentioning people) are not unsafe solely because they contain sensitive business context; document-level access controls remain responsible for deciding what each user can retrieve.
- **Output Rails**:
  - **Toxicity & Compliance Filtering**: Prevents generation of harmful, biased, or non-compliant content.
  - **Grounding & Factuality Verification**: The chat agent is instructed to ground citations in retrieved RAG context and distinguish sourced claims from internal knowledge.
- The chat service owns the NeMo configuration and applies the checks during
  request processing.

### Local development jailbreak heuristic

When `APP_ENV=development`, the application removes NeMo's `jailbreak detection heuristics` flow from the runtime input-rail configuration. This is a targeted development workaround: the heuristic's no-endpoint fallback loads `gpt2-large` and performs synchronous CPU perplexity checks inside the chat request, which can block the chat service's event loop. The application prompt-injection checks and the Llama Guard input/output flows remain enabled. This reduces one defense layer; those remaining controls are not equivalent substitutes for the heuristic.

Outside development, the heuristic flow remains configured. Set `rails.config.jailbreak_detection.server_endpoint` to a dedicated, monitored heuristic service before deployment. Leaving it empty makes NeMo fall back to the in-process GPT-2 Large implementation; do not use that fallback in a production chat worker.

---

## 4. OPA RBAC & Document-Level Corpus Isolation (`services/auth-service/src/opa.py`)

- **Provisioning guide**: For practical user creation, group assignments, upload
  flags, and the behavior of `config/users.yaml`, see
  [Permissions and groups](permissions_and_groups.md).
- **Open Policy Agent (OPA) Enforcement (`opa.py`)**:
  - The Rego policy defines chat (`chat:invoke`, `chat:read`, `chat:write`, `chat:delete`), tool (`tool:web_search`, `tool:doc_search`), document (`document:upload_common`, `document:upload_private`, `document:read`, `document:delete`), and HITL (`hitl:approve`, `hitl:reject`) rules. Tool access, document uploads/individual reads/deletes, and HITL decisions call OPA; chat CRUD remains isolated by per-user database queries.
  - Search-tool entitlements come from policy groups (`web-search-enabled`, `document-search-enabled`, or `demo-full-access`); chat requests cannot grant themselves tool access. Document-level visibility filtering remains an additional resource-level check.
  - Docker Compose and Helm run OPA with the Rego policy; backend decisions go to `OPA_URL`. There is no local policy fallback or authorization bypass: a missing OPA URL, server error, or malformed response is denied.
  - Exposes `POST /authorize` on the Authentication Service. Knowledge-service uploads, individual document reads, and deletes call the corresponding Rego actions through the knowledge API authorization helper. Document listing and retrieval also retain group-based database filters; see `opa_implementation_gap.md` for the remaining enforcement boundary.
- **Metadata-Driven Access Control (`services/knowledge-service/src/retrieval/filters.py`)**:
  - Every ingested document chunk in the Neo4j-backed vector index carries visibility metadata.
  - At query time, the retriever applies mandatory access predicates to vector and full-text searches, preventing retrieval of unauthorized chunks.
- **Scoped document retrieval**:
  - When a user selects documents, pages, or chunks, those filters are applied by the retriever before results are exposed to the chat agent.

---

## 5. Secrets & Credential Governance

- **No Hardcoded Secrets**: API keys, database passwords, S3 secret keys, Neo4j credentials, and JWT signing secrets are loaded from the shared, git-ignored `config/secrets.env` or container environment variables.
- **Service Account Credentials**: External cloud credentials (such as `config/google_credentials.json`) are isolated in `config/` and excluded from container build contexts via `.dockerignore`.
- **Google Workspace OAuth grants**: The optional Workspace integration is deployment-disabled by default, then requires per-user opt-in and Google consent. OAuth uses a one-use state plus PKCE; token JSON is Fernet-encrypted in `google_workspace_accounts` with a deployment-only key. Per-tool MCP calls use a temporary one-user credential directory and remove it after the call. Never log tokens or commit the encryption key. See [Google Workspace Integration](google_workspace_integration.md) for setup and rotation requirements.
  - **Workspace HITL**: Gmail body/attachment reads and Workspace mutations are approval-gated. Decisions require an authorized person other than the requester, are bound to the user, chat, exact tool, and argument hash, and transition atomically from pending. Audit logs record actor/request metadata without logging tool arguments.
- **In-App Privacy Documentation**: English and Italian GDPR/data-privacy notices are bundled directly in the client (`client/src/docs/privacy.en.md`, `privacy.it.md`) and accessible via `/privacy` (`PrivacyPage.tsx`).
