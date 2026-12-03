# Chat Agent and Tools

Each chat turn runs through an orchestrator in `server/src/features/rag/chat/agents/orchestrator.py`. It plans the work from the user's intent, invokes only the needed specialists, and always passes their results through a separate answer-synthesis stage. The synthesizer has no tools, so retrieval cannot end the turn with source titles alone; it streams the final user-facing answer after specialist work is complete.

The chat pipeline uses **plan-then-execute**, not a ReAct loop. The intent planner produces a bounded task list; the orchestrator runs those selected tools and specialists (in parallel when independent), then passes their findings to the synthesizer. It does not repeatedly return to the planner to choose another action based on each tool result. The event-stream loop only forwards progress and answer events; it is not an agent reasoning loop.

## Orchestrator and specialists

- **Intent router** selects web search, authorized document retrieval, uploaded-file reading, Markdown creation, and/or code generation. Search actions are filtered against the server's OPA decision for the current user.
- **Web researcher** queries the configured SearXNG JSON API, summarizes up to `WEB_SEARCH_TOP_PAGES` results, and retains citations to the returned pages.
- **Document researcher** searches the existing group-scoped retriever, then summarizes relevant passages. The chat UI does not offer per-turn document selection; access remains policy- and group-enforced.
- **File reader** extracts text from PDF, TXT, CSV, XLS, and XLSX files, and uses the configured vision-capable chat model to describe uploaded raster images. It summarizes the extracted content and cites the uploaded files.
- **Markdown writer** creates a `.md` file in the current chat's storage directory and adds a preview link to the response.
- **Code specialist** generates or reviews Python, JavaScript, or TypeScript. When the request asks to run or test code, the user must explicitly approve that exact workspace before it runs.
- **Answer synthesizer** returns a direct answer, incorporating specialist findings and their citations. If the model returns no text, the orchestrator falls back to the specialist summaries instead of silently returning only sources.

## Configuration and uploads

`server/config/chat.yaml` gives intent routing, web/document research, file reading, vision, Markdown writing, code generation, and answer synthesis separate `llm_*` settings. Each agent can independently select its model, provider, temperature, token limit, and reasoning configuration. Docker Compose starts a SearXNG container and points the chat service to it at `http://searxng:8080`; its JSON API is enabled in `docker/searxng/settings.yml`. The instance is exposed on `http://localhost:8088` by default; configure `SEARXNG_HOST`, `SEARXNG_PORT`, and a strong `SEARXNG_SECRET` in `server/config/secrets.env` before deployment. For a backend running outside Compose, set `SEARXNG_URL` to the instance base URL. The file also sets `WEB_SEARCH_TOP_PAGES` (default `5`) and upload bounds: up to five files, 10 MB per file, 20 MB total, and 20 pages per PDF. Independent retrieval, file-reading, and code-generation specialists run concurrently; code waits for uploaded-file findings when those are needed, and execution requests wait for approval. Markdown creation waits for specialist findings, and answer synthesis runs last. The supported uploaded formats are PDF, TXT, CSV, XLS, XLSX, PNG, JPG/JPEG, WEBP, and BMP. Uploaded content is treated as untrusted data, extracted content is bounded before summarization, and code execution only receives validated text workspace files.

The web and document actions are granted by the configured OPA policy: `web-search-enabled` grants web search, `document-search-enabled` grants document search, and `demo-full-access` grants both. The local fallback policy is implemented in `server/src/features/authentication/opa.py`; `server/config/opa/rbac.rego` is the policy source for a separately deployed OPA server. Document visibility remains enforced by the retriever and the user's groups.

## Progress and approvals

The UI receives concise status updates for intent routing, specialist work, and final answer generation. These updates describe observable work and do not expose private chain-of-thought. The final answer itself streams as cumulative text from the tool-free synthesizer.

Every code run requires explicit user approval, regardless of automatic-approval settings. Approved code executes in the separate `code-runner` container, with no network, host/repository mounts, or application credentials. Workspaces are temporary; Python uses pytest, JavaScript uses Node's test runner, and TypeScript uses `tsx`.

## Running the sandbox

The Docker Compose stack builds and starts `code-runner` automatically. It uses a private shared job volume for requests/results and runs with `network_mode: none`, a read-only root filesystem, dropped Linux capabilities except those required for the worker to drop privileges for child processes, and explicit resource limits. Do not mount host files or credentials into the runner.

All chat turns use the General orchestrator, which selects tools and specialists from the user's request. The former workflow-specific chat modes, one-agent tool-selection implementation, and LaTeX report capability have been removed.
