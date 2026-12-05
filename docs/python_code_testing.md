# Python Code Agent and Testing

The code specialist is implemented with Hugging Face `smolagents.CodeAgent` and
OpenRouter. Its Python actions run through smolagents' `DockerExecutor`. When
web search is enabled for the user, the agent gets an smolagents-compatible
adapter to the application's SearXNG service. Generated tests and requested
code execution run as actions in the same Docker-backed kernel, rather than in
the API process.

## Execution and approvals

- Compose defaults in `config/secrets.env` are
  `SMOLAGENTS_DOCKER_PORT=8888`,
  `SMOLAGENTS_DOCKER_NETWORK=ai-enterprise-smolagents-search`, and
  `SMOLAGENTS_SEARXNG_URL=http://searxng:8080`. `start-dev.ps1` starts selected
  Compose services, including OPA and SearXNG when required.
- Chat runs in a container in the Compose setup, so DockerExecutor needs an
  explicitly reachable, restricted Docker daemon. Configure `DOCKER_HOST` with
  TLS/authentication and set `SMOLAGENTS_DOCKER_BIND_HOST` to an address
  reachable by the chat service. Do not mount the unrestricted host Docker
  socket into chat.
- Starting a CodeAgent task requires explicit chat-scoped approval. Approval is
  bound to the user, chat, bounded workspace, task, search permission, executor,
  and action-step limit.
- The sandbox image uses pinned Python packages on a minimal Python base image.
  The execution container has a read-only root filesystem, dropped Linux
  capabilities, no-new-privileges, bounded CPU, memory, process count, and a
  temporary writable directory.
- The OpenRouter key remains in the chat service and is not forwarded to the
  execution container.
- The search adapter calls only the application's SearXNG endpoint. Connect the
  sandbox to the dedicated Docker bridge shared with SearXNG. Compose disables
  IP masquerading on this bridge, and SearXNG remains dual-homed so it can
  perform searches. **This does not guarantee egress isolation on Docker
  Desktop**: enforce outbound restrictions with the Docker host/firewall before
  running untrusted code. Also firewall host-gateway access. Search results and
  code output are untrusted data.
- smolagents' Docker executor uses a Jupyter Kernel Gateway port.
  `SMOLAGENTS_DOCKER_PORT` defaults to `8888`; choose a unique port per service
  process. `SMOLAGENTS_DOCKER_NETWORK` defaults to the dedicated Compose network
  `ai-enterprise-smolagents-search`. `SMOLAGENTS_SEARXNG_URL` defaults to
  `http://searxng:8080` and must resolve inside that network. Protect the Docker
  API with TLS/authentication and keep it unreachable from the sandbox network
  and untrusted clients.

## Python downloads

When the agent returns a complete implementation, it emits a dedicated
`python-file` code fence. The chat UI renders it as a Python artifact with Copy
and Download `.py` controls. The downloaded artifact is generated locally from
the saved assistant message; no separate file-storage endpoint is required.

## Repository tests

The repository's tests are separate from generated-code execution. The focused
chat tests currently cover the filesystem Harness and bridge; run them from
`services/chat-service/` with `uv run python -m pytest tests`. Add tests for
CodeAgent behavior in the chat service's own `tests/` directory as that feature
is extended. Generated code still runs only inside the configured DockerExecutor.
