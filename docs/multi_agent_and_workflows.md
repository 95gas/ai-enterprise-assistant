# Chat Agent and Tools

Each chat turn runs through an orchestrator in `services/chat-service/src/agents/orchestrator.py`. It plans the work from the user's intent, invokes only the needed specialists, and always passes their results through a separate answer-synthesis stage. The synthesizer has no tools, so retrieval cannot end the turn with source titles alone; it streams the final user-facing answer after specialist work is complete.

The chat pipeline uses **plan-then-execute with one bounded recovery pass**, not a ReAct loop. The intent planner produces a bounded task list; the orchestrator runs those selected tools and specialists (in parallel when independent), then passes their findings to the synthesizer. If a search returns no usable evidence, the orchestrator performs at most one reformulated retry with the same or an alternative permitted search tool before synthesis. It does not repeatedly return to the planner. The event-stream loop only forwards progress and answer events; it is not an agent reasoning loop.

Routing first runs the typed query rewriter (`services/chat-service/src/agents/planner.py`) with recent conversation as native PydanticAI message history. It resolves contextual references into a standalone request while preserving the user's source, intent, and authorization boundaries. The separate typed intent router then receives that rewritten request, a sample of the user's authorized document names, and per-specialist availability; it returns intended specialist tasks, including tasks whose specialists are unavailable. Runtime policy filters unavailable tasks before execution and reports the limitation rather than substituting a source. Tasks for the same user goal share a goal ID, so runtime policy also suppresses a different available source if the planner marks it as a substitute for an unavailable task. This lets contextual follow-ups preserve their earlier source and intent without phrase-specific follow-up matching. The rewrite and router prompts both prohibit treating a vague continuation of a mutating request as confirmation; specialist-level approvals remain enforced. Pure greetings in conversations without prior history take a deterministic fast path that skips both model calls, while short messages in an existing conversation are rewritten and routed with their history.

## Agent skills and prompts

Agent system prompts and routing metadata are maintained as standard skill files under `services/chat-service/src/agents/skills/<skill-name>/SKILL.md`. Each file has YAML frontmatter (`name`, `description`, and `metadata.agent_name`; routed specialists also set `metadata.router_action`) followed by the agent's system prompt. The intent router's few-shot examples live in `intent-router/references/examples.md`. `SkillRegistry` validates and caches the files; `LLMConfig.skill` resolves a configured prompt at settings load time. Keep model parameters and agent `user_prompt` templates in `services/chat-service/config/chat.yaml`, but edit the skill file rather than YAML when changing system behavior. Skill-template placeholders use safe `{snake_case}` rendering so embedded JSON/schema braces remain literal. Add or update the matching skill whenever the router's `Action` literal changes.

## Orchestrator and specialists

- **Intent router** selects web search, authorized document retrieval, uploaded-file reading, Markdown creation, and/or code generation. Search actions are filtered against the server's OPA decision for the current user.
- **Web researcher** queries the configured SearXNG JSON API, summarizes up to `WEB_SEARCH_TOP_PAGES` results, and retains citations to the returned pages.
- **Document researcher** searches the existing group-scoped retriever, then summarizes relevant passages. The chat UI does not offer per-turn document selection; access remains policy- and group-enforced.
- **File reader** extracts text from supported chat uploads and uses the configured vision-capable chat model to describe uploaded raster images. It summarizes the extracted content and cites the uploaded files. The completed turn returns attachment metadata (filename and a bounded content summary); the client saves this metadata on the corresponding user message in the chat conversation JSON. Original chat-upload bytes are not persisted.
- **Markdown writer** creates a `.md` file in the current chat's storage directory and adds a preview link to the response.
- **Code specialist** uses smolagents `CodeAgent` with OpenRouter and an smolagents-compatible adapter to the application's SearXNG search service when web search is authorized. Generated Python actions and tests execute through smolagents' Docker executor. See [Python Code Agent and Testing](python_code_testing.md).
- **Answer synthesizer** returns a direct answer, incorporating specialist findings and their citations. If the model returns no text, the orchestrator falls back to the specialist summaries instead of silently returning only sources.

## Configuration and uploads

`services/chat-service/config/chat.yaml` gives intent routing, web/document
research, file reading, Markdown writing, code generation, Workspace, and
filesystem separate `llm_*` settings. Shared vision and synthesis model defaults
live in root `config/models.yaml`. Chat system prompts are resolved from their
service-local `skills/`; model parameters and user-prompt templates remain in
YAML. Workspace and filesystem use dedicated model configurations instead of
borrowing synthesis settings. Each agent can independently select its model,
provider, temperature, token limit, and reasoning configuration.

The chat composer model picker uses the curated `chat_models` list in root
`config/models.yaml`. These entries are OpenRouter model IDs exposed to the
client as available choices; the chat API validates each submitted selection
against this list. A selection overrides `llm_synthesis.model_name` for that
turn's final user-facing answer only. It does not replace the independent
`llm_*` configurations used by the planner, specialists, vision/file reading,
or other services. The current catalog contains only GPT-6 Luna; add an entry
only when that model is available to the deployment through OpenRouter.

Docker Compose starts SearXNG and points the chat service to it at
`http://searxng:8080`; its JSON API is enabled in `docker/searxng/settings.yml`.
The instance is exposed on `http://localhost:8088` by default; configure
`SEARXNG_HOST`, `SEARXNG_PORT`, and a strong `SEARXNG_SECRET` in
`config/secrets.env` before deployment. The smolagents-compatible search
tool queries that same SearXNG service, and is only supplied to the CodeAgent
when the current user is authorized for web search. The sandbox joins the
dedicated bridge that SearXNG shares; IP masquerading is disabled on that
network, but this is not a complete egress control on Docker Desktop. Apply
host/firewall restrictions before running untrusted code.

The file also sets `WEB_SEARCH_TOP_PAGES` (default `5`) and upload bounds: up to
five files, 10 MB per file, 20 MB total, and 20 pages per PDF. Independent
retrieval, file-reading, and code-generation specialists run concurrently; the
CodeAgent waits for needed uploaded-file findings and requires explicit approval
before starting its Docker-backed task. Markdown creation waits for specialist
findings, and answer synthesis runs last. The supported chat-upload formats are
PY, JS, TS/TSX, JSX, JSON, TOML, YAML, HTML, CSS, TXT, MD, PDF, CSV, XLS/XLSX,
PNG, JPG/JPEG, WEBP, and BMP. Uploaded content is treated as untrusted data,
extracted content is bounded before summarization, and the CodeAgent receives
only validated text workspace files.

When the deployment and user have enabled Google Workspace and the current chat has opted in, mailbox requests such as “latest email”—including contextual follow-ups—route to the Workspace specialist rather than document search. If Workspace is unavailable, the planner preserves that intended source and the orchestrator reports that the mailbox was not searched. The specialist discovers the complete upstream MCP tool catalog, chooses a tool and arguments, and invokes `uvx workspace-mcp --single-user` with that user's temporary credentials only. Gmail content reads and Workspace mutations pause for approval; a denial is passed into synthesis as a structured tool result. See [Google Workspace Integration](google_workspace_integration.md) for OAuth, secret configuration, and tool classification details.

Chat uploads are parsed through the MIT-licensed `attachments` library (`attachments==1.1.0`) in `services/chat-service/src/tools/attachments.py`. The server uses its local PDF/OCR, spreadsheet, HTML, image, and text processors; it does not enable the library's remote service fallback. Existing request limits, PDF page limits, pixel limits, and per-message metadata persistence remain enforced by the application. The server runtime is Python 3.11 because the current library release requires it.

The web and document actions are granted by the Rego policy served by the Docker Compose or Helm OPA deployment: `web-search-enabled` grants web search, `document-search-enabled` grants document search, and `demo-full-access` grants both. The application has no local policy fallback and denies authorization when OPA is not configured or unavailable. Document visibility also remains enforced by knowledge-service and the user's groups. The request's `internal_knowledge` flag is honored: when `false`, document search is disabled for that turn even if OPA would allow it (it defaults to `true` for API compatibility). Hybrid retrieval fuses vector and full-text results with Reciprocal Rank Fusion, applies a relative score threshold instead of the old absolute `0.8` cutoff, and optionally reranks candidates with the configured PydanticAI reranker (`RERANKER_MODE`).

## Progress and approvals

The UI receives concise status updates for intent routing, specialist work, bounded search retries, and final answer generation. Progress frames carry a `detail` field with observable routing diagnostics (available/selected actions, routing overrides, retry reason, and result counts). When `OTEL_ENABLED` is true, chat-service exports sanitized FastAPI request spans and `chat.router.*` attributes to the configured OTLP endpoint; prompts and tool arguments are not recorded. These updates describe observable work and do not expose private chain-of-thought. The final answer itself streams as cumulative text from the tool-free synthesizer: over Socket.IO through `realtime-service`, or as SSE via `POST /general/v0/chats/{chat_id}/invoke/stream` on `chat-service`.

Starting a code-agent task requires explicit user approval, regardless of automatic-approval settings. The approval is bound to the chat, user, task, bounded workspace, search permission, and step limit. Python actions run in a DockerExecutor container with resource and capability restrictions. The OpenRouter key remains outside the sandbox. The SearXNG search adapter is available only when authorized and only needs access to SearXNG over the dedicated Docker bridge.

Assistant Python fences have collapsible, copyable code blocks. The dedicated `python-file` artifact fence also provides a Download `.py` button.

Workspace approvals use the same chat-scoped HITL gate and are bound to the authenticated user, chat, exact tool name, and argument hash. In multi-worker deployments, configure shared HITL persistence with `HITL_REDIS_URL` so an approval decision resolves the request created by another worker.

## Running the sandbox

smolagents' DockerExecutor requires a Docker API endpoint and a return path to
its Jupyter Kernel Gateway port. Configure `DOCKER_HOST` for a dedicated or
restricted daemon plus `SMOLAGENTS_DOCKER_BIND_HOST` and
`SMOLAGENTS_DOCKER_PORT`. Do not mount the host's unrestricted Docker socket
into the chat service or expose the Docker API to users. The sandbox should join
only the dedicated SearXNG bridge, with IP masquerading disabled. This setting
alone does not guarantee blocked egress on Docker Desktop: validate firewall
rules for the daemon. Firewall host-gateway access and protect the Docker API
with TLS/authentication.

All chat turns use the General orchestrator, which selects tools and specialists from the user's request. The former workflow-specific chat modes, one-agent tool-selection implementation, and LaTeX report capability have been removed.
