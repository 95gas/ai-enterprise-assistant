# Chat Pipeline Improvement Plan & MCP Evaluation

This document outlines a prioritized plan to improve the chat orchestration, retrieval, streaming, and evaluation pipeline, along with an architectural assessment of whether to adopt the Model Context Protocol (MCP).

> **Implementation status:** the phases below have been implemented. Tool selection now
> uses a per-turn strict PydanticAI result schema, available-tool-only prompts and
> few-shot examples, native message history, a greeting fast path, and one bounded
> search-retry pass. `internal_knowledge` is honored end-to-end, retrieval uses RRF
> with a relative threshold and optional PydanticAI reranking, document evidence is
> token-budgeted, small evidence skips intermediate summarization, guardrails run on
> a streaming cadence, and the chat service exposes SSE streaming. A routing golden
> set lives in `server/config/evaluation/datasets/tool_selection.yaml` with a harness
> in `server/src/features/evaluation/tool_selection.py` and the CLI
> `server/scripts/evaluate_tool_selection.py`. Run it with
> `uv run python -m scripts.evaluate_tool_selection` from `server/`.

---

## 1. Should We Use MCP?

**Short answer:** **Not for the core internal chat tools today**; **yes selectively** if you introduce external third-party connectors or want to expose the RAG retriever to external AI clients.

### Why MCP is a poor fit for the current core tools

The core chat pipeline currently exposes five tightly scoped capabilities (`document_search`, `web_search`, `read_files`, `write_markdown`, `code`) wired directly in Python through `OrchestratorDeps` (`../server/src/features/rag/chat/agents/deps.py`):

- **Per-request security & visibility injection:** `ChatService.invoke()` (`../server/src/features/rag/chat/core/service.py`) injects OPA tool permissions (`doc_search_allowed`, `web_search_allowed`), user identity, and Neo4j `user.groups` visibility filters directly into `DocSearchTool` and `WebSearchTool`.
- **Shared execution state & provenance:** `ExecutionState` assigns sequential `reference_id` citations across specialists, and tools register/advance `KnowledgeSourceID` (UUIDv7) provenance records directly.
- **Streaming progress & HITL approvals:** Tools emit live `ProgressReporter` events (`start`, `complete`, `error`) to the response stream. The smolagents CodeAgent task is bound to the chat-scoped `HITLGate` approval.

Wrapping these in-process or intra-cluster tools behind MCP servers adds serialization and transport hops and requires re-implementing auth, group visibility, provenance, and progress streaming across the MCP boundary—without fixing the actual bottlenecks in routing, scoring, and LLM latency.

### Where MCP *does* make sense

- **External enterprise connectors:** Integrating SharePoint, Jira, Confluence, Slack, GitHub, CRM systems, or SQL/BI tools that evolve independently of the chat service or already provide standard MCP servers.
- **Exposing retrieval to external clients:** Publishing `server/src/features/rag/knowledge/` as an MCP server if external agents (IDE assistants, internal bots) need to query the RBAC-filtered Neo4j retriever, while keeping OPA/visibility enforcement at the retrieval service boundary.
- Note that `mcp==1.20.0` is already declared in `../server/pyproject.toml`, so an MCP client adapter can be added incrementally for external connectors without rewriting internal specialists.

---

## 2. Prioritized Improvement Plan

### Phase 1 — Adaptive Orchestration & Smarter Routing

1. **Add a bounded retrieval fallback/retry loop**
   - **Current state:** `OrchestratorAgent.run_agent()` (`../server/src/features/rag/chat/agents/orchestrator.py`) is strictly single-pass (`IntentPlanner` → parallel specialists → `AnswerSynthesizer`). If `document_search` returns `0` sources or `summarize_sources` finds no relevant evidence, synthesis runs with empty findings.
   - **Improvement:** Add a bounded second pass (max 1 retry): if `document_search` returns no usable evidence, reformulate the search query once or automatically fall back to `web_search` when permitted by OPA.

2. **Use a fast, non-reasoning model for routing/titles and add deterministic fast-paths**
   - **Current state:** `llm_intent` and `llm_chat_name` in `../server/config/chat.yaml` both have `reasoning_enabled: true` (`reasoning_effort: "low"`) and `max_tokens: 10000`.
   - **Improvement:** Switch `llm_intent` and `llm_chat_name` to a low-latency model with `reasoning_enabled: false` (which `build_pydantic_ai_model()` now supports independently of `llm_synthesis`), and add lightweight deterministic fast-paths (e.g., pure greetings) before calling `IntentRouter`.

3. **Resolve the unused `internal_knowledge` flag**
   - **Current state:** `ChatInvokeRequest` (`../server/src/features/rag/chat/api/schemas.py`) defines `internal_knowledge: bool = False`, and the frontend (`../client/src/routes/ask/AskPage.tsx`) sends `true`, while `ChatService` ignores it completely.
   - **Improvement:** Either remove the dead field cleanly across client/gateway/chat APIs or wire it as an explicit per-turn user preference bounded by OPA (`doc_search_allowed and request.internal_knowledge`, defaulting to `True` for API compatibility).

---

### Phase 2 — Retrieval Scoring, Reranking & Token Budgeting

1. **Fix the score-normalization vs. cutoff mismatch**
   - **Current state:** `CustomRetriever._get_search_index_query()` (`../server/src/features/rag/knowledge/retrieval/retriever.py`) normalizes each search branch (`vector` and `fulltext`) by dividing by `max(score)`. This forces the top chunk of *every* query to `1.0` regardless of actual semantic relevance, while `ChatService` configures `SimilarityPostprocessor(similarity_cutoff=0.8)` relative to that artificial `1.0`. Meanwhile, `rerank_nodes()` is commented out in `CustomRetriever.retrieve_default()`.
   - **Improvement:** Replace `score / max` with **Reciprocal Rank Fusion (RRF)** (or calibrated unnormalized scoring) and enable the configured reranker (`../server/src/features/rag/knowledge/retrieval/reranker.py`) with a calibrated relevance threshold.

2. **Enforce an actual token budget in `DocSearchTool`**
   - **Current state:** `process_nodes()` (`../server/src/features/rag/chat/tools/doc_search.py`) computes `token_limit = max_context_window // 4` and sums `total_tokens`, but when `extract_all=False` (the default) it never stops adding nodes past `token_limit`. Downstream stages then rely on hard character slicing (`[:2500]` in `summarize_sources`, `[:5000]` in `OrchestratorAgent._specialist_context`, and `truncate_text()` in `AnswerSynthesizer`).
   - **Improvement:** Enforce the token budget on ranked/reranked nodes during `process_nodes()` so top-relevant chunks are preserved intact rather than arbitrarily truncated.

3. **Decouple `ChatService` from direct Neo4j access**
   - **Current state:** `ChatService.invoke()` instantiates `CustomRetriever` directly in-process using `main_agent.get_neo4j_connection()`.
   - **Improvement:** Route `DocSearchTool` through the standalone Knowledge Retrieval service (`../server/src/features/rag/knowledge/`) HTTP contract so the chat microservice remains stateless and independently scalable.

---

### Phase 3 — Latency, Streaming & Guardrail Performance

1. **Make `summarize_sources` conditional**
   - **Current state:** Every search turn runs an extra LLM call (`summarize_sources()` in `../server/src/features/rag/chat/agents/specialists.py`) before `AnswerSynthesizer`, which already receives `{citations}` directly.
   - **Improvement:** Skip the intermediate summarization hop when total retrieved source tokens fit comfortably within `llm_synthesis`'s prompt budget, reserving `summarize_sources` for large multi-source or combined web + document results.

2. **Avoid running Llama Guard on every streamed token chunk**
   - **Current state:** `handle_streaming_response()` (`../server/src/api/conversation.py`) awaits `guardrails.check_output(user_input, response)` on every `str` prefix yielded during streaming.
   - **Improvement:** Buffer streamed chunks and run intermediate checks on a cadence (e.g., sentence or character intervals) plus the final complete response, eliminating per-token guardrail serialization overhead.

3. **Support live streaming on the FastAPI chat endpoint**
   - **Current state:** `invoke_chat()` (`../server/src/features/rag/chat/api/routes/chats.py`) discards `str` chunks (`if isinstance(response, str): continue`) and only returns the final JSON payload, forcing live streaming to go through the legacy Flask/Socket.IO gateway.
   - **Improvement:** Add an SSE/streaming response mode to the FastAPI chat route so clients can stream tokens and `AgentProgress` events directly from the chat microservice.

---

### Phase 4 — Observability & End-to-End Evaluation

1. **Expose routing and retrieval diagnostics**
   - **Current state:** `handle_streaming_response()` (`../server/src/api/conversation.py`) hardcodes `"detail": None` on `agent-action` frames even though `AgentProgress.detail` exists.
   - **Improvement:** Propagate `AgentProgress.detail` and emit OpenTelemetry span attributes for selected `IntentPlan.actions`, OPA-denied/dropped tools, retrieved chunk counts, and post-rerank counts.

2. **Benchmark tool selection and RAG end-to-end**
   - **Current state:** `server/src/features/evaluation/` runs Ragas/NeMo metrics against static samples, without executing `OrchestratorAgent` to measure live routing or retrieval behavior.
   - **Improvement:** Add an evaluation harness that runs `OrchestratorAgent` against a golden dataset measuring (a) tool-selection precision/recall (`document_search`, `web_search`, both, or none), (b) retrieval context recall/precision, and (c) answer faithfulness.
