# Chat Agent and Tools

The chat service uses one PydanticAI agent (`server/src/services/chat/agents/tool_agent.py`) for every chat turn. The model chooses among the capabilities enabled for that request rather than routing work through specialist agents.

## Available capabilities

- **Document retrieval** calls the existing retriever with the signed-in user's groups and selected document, page, and chunk filters. It is available only when document search is enabled for the request.
- **Web search** retrieves public web results and excerpts. It is available only when web search is enabled.
- **Markdown and LaTeX files** writes `.md` documents and complete `.tex` reports into the current chat's storage directory. The chat UI previews Markdown, shows LaTeX source, and provides authenticated downloads for the chat owner.
- **Code writing and testing** accepts Python, JavaScript, or TypeScript source and optional project files. Every run requires explicit user approval, regardless of automatic-approval settings, and executes in the separate `code-runner` container, with no network, host/repository mounts, or application credentials. Workspaces are temporary; Python uses pytest, JavaScript uses Node's test runner, and TypeScript uses `tsx`.

The workspace tool accepts only supplied text files (up to 100 files and 1 MB total). It does not read or modify the user's local repository. Code execution is bounded by a 20-second process timeout, CPU/memory/file limits, and a 64-process container limit.

## Progress and approvals

The UI receives concise tool lifecycle and progress summaries. These are not private chain-of-thought. A code tool call pauses for approval; after approval, the app retries the turn and the backend verifies the approved code/workspace hash before execution.

## Running the sandbox

The Docker Compose stack builds and starts `code-runner` automatically. It uses a private shared job volume for requests/results and runs with `network_mode: none`, a read-only root filesystem, dropped Linux capabilities except those required for the worker to drop privileges for child processes, and explicit resource limits. Do not mount host files or credentials into the runner.

Old workflow names are accepted as compatibility aliases but now use the same tool-enabled agent. Notes, ticketing, specialist-agent routing, MCP tool registration, and the separate follow-up-question workflow have been removed.
