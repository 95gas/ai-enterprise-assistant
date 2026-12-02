# Security, Privacy, PII Redaction & Guardrails

`ai-enterprise-assistant` is built for regulated enterprise environments where data confidentiality, prompt injection defense, and strict access controls are mandatory. Security controls are enforced across four concentric layers.

---

## Defense-in-Depth Architecture

```mermaid
flowchart TD
    Req["Incoming User Request"] --> Auth["Layer 1: Identity & Auth<br/>(JWT + LDAP / DB Hashing)"]
    Auth --> InGuard["Input Guardrails<br/>(NVIDIA NeMo Guardrails)"]
    InGuard --> Agents["Multi-Agent & LLM Execution"]
    Agents --> OutGuard["Output Guardrails<br/>(Hallucination & Policy Check)"]
    OutGuard --> Resp["Response to Client"]
    Docs["Uploaded document pages"] --> PII["PII Redaction<br/>(document chunk text)"]
    PII --> Chunks["Chunking, embeddings & indexing"]
    Logs["Application logs"] --> LogPII["PII Redaction"]
```

---

## 1. Identity & Authentication (`services/authentication/`)

- **Dual-Mode Authentication (`manager.py`)**:
  - **LDAP / Active Directory (`ldap.py`)**: Authenticates corporate users against enterprise directory servers and maps LDAP security groups to application roles defined in `server/config/users.yaml`.
  - **Local Database Auth (`database.py` & `hashing.py`)**: Supports standalone deployments with salted, cryptographically strong password hashes (validated by `server/tests/test_authentication_hashing.py`).
- **Stateless JWT Session Management (`jwt_manager.py`)**:
  - Issues signed tokens containing `sub` (user ID), `roles`, and expiration claims (`exp`).
  - Frontend `AuthProvider.tsx` and `ProtectedRoute.tsx` manage token storage, automatic session validation, and route protection.

---

## 2. Automated PII Redaction (`common/privacy/pii_redactor.py`)

`pii_redactor.py` masks PII in document chunk text before embedding and indexing, in retrieved document-source excerpts (including previously saved conversations), and in application logs before they are written or displayed. Table source text is masked before table-description generation. Chunk metadata such as filenames and source-location indexes is preserved.

- **Detected Entities**: Email addresses, phone numbers, Social Security / national ID numbers, credit card numbers, IP addresses, and custom enterprise identifiers.
- **Redaction Strategy**: Replaces detected sensitive spans with the configured replacement text (by default, `[PII REDACTED]`).
- **Chat content**: Chat questions, conversation history, generated answers, and chat titles are not masked by this layer. Guardrails and access controls continue to apply independently.
- **Verification**: Covered by unit tests in `server/tests/test_pii_redactor.py`.

---

## 3. Programmable AI Safety with NVIDIA NeMo Guardrails (`common/privacy/nemo_guardrails.py`)

The platform integrates **NVIDIA NeMo Guardrails**, configured in `server/config/chat.yaml` under `guardrail.llm` and `guardrail.rails`:

- **Input Rails**:
  - **Jailbreak & Prompt Injection Detection**: Blocks adversarial attempts to override system prompts or extract internal instructions.
  - **Topical Boundaries**: Ensures conversations remain within authorized enterprise domains and rejects out-of-policy requests.
  - **Access-controlled document lookups**: Ordinary requests for facts in enterprise documents (including contracts or documents mentioning people) are not unsafe solely because they contain sensitive business context; document-level access controls remain responsible for deciding what each user can retrieve.
- **Output Rails**:
  - **Toxicity & Compliance Filtering**: Prevents generation of harmful, biased, or non-compliant content.
  - **Grounding & Factuality Verification**: The chat agent is instructed to ground citations in retrieved RAG context and distinguish sourced claims from internal knowledge.
- **Verification**: Covered by `server/tests/test_nemo_guardrails.py`.

---

## 4. OPA RBAC & Document-Level Corpus Isolation (`services/authentication/opa.py`)

- **Open Policy Agent (OPA) Enforcement (`opa.py`)**:
  - Enforces role-based and group-based access control across chat (`chat:invoke`, `chat:read`, `chat:write`, `chat:delete`), tools (`tool:web_search`, `tool:doc_search`), document ingestion (`document:upload_common`, `document:upload_private`, `document:read`, `document:delete`), and HITL approval decisions (`hitl:approve`, `hitl:reject`).
  - Search-tool entitlements come from policy groups (`web-search-enabled`, `document-search-enabled`, or `demo-full-access`); chat requests cannot grant themselves tool access. Document-level visibility filtering remains an additional resource-level check.
  - Supports remote OPA server evaluation (`OPA_URL`) with fail-closed behavior (`OPA_FAIL_CLOSED=true`) and deterministic local policy fallback when no external OPA server is configured. `config/opa/rbac.rego` provides the equivalent policy for a separately deployed OPA server.
  - Exposes `POST /authorize` on the Authentication Service and `require_opa_permission(...)` FastAPI / Flask guards.
- **Metadata-Driven Access Control (`services/rag/filters.py`)**:
  - Every ingested document chunk in the Vector Store and node in Neo4j carries ownership and role metadata (`owner_id`, `allowed_roles`, `tenant_id`).
  - At query time, `RetrieverFilters` injects mandatory access predicates into both `VectorRAG` and `GraphRAG`, ensuring users can never retrieve or infer knowledge from unauthorized documents.
- **Scoped document retrieval**:
  - When a user selects documents, pages, or chunks, those filters are applied by the retriever before results are exposed to the chat agent.

---

## 5. Secrets & Credential Governance

- **No Hardcoded Secrets**: API keys, database passwords, S3 secret keys, Neo4j credentials, and JWT signing secrets are loaded from the shared, git-ignored `server/config/secrets.env` or container environment variables.
- **Service Account Credentials**: External cloud credentials (such as `server/config/google_credentials.json`) are isolated in `server/config/` and excluded from container build contexts via `.dockerignore`.
- **In-App Privacy Documentation**: Localized GDPR/data-privacy notices are bundled directly in the client (`client/src/docs/privacy.en.md`, `privacy.it.md`, `privacy.zh.md`) and accessible via `/privacy` (`PrivacyPage.tsx`).
