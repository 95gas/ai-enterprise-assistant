# Python Code Agent and Testing

The code specialist is implemented with Hugging Face `smolagents.CodeAgent` and
OpenRouter. Its Python actions run through smolagents' `DockerExecutor`. When
web search is enabled for the user, the agent gets an smolagents-compatible
adapter to the application's SearXNG service. Generated tests and requested
code execution run as actions in the same Docker-backed kernel, rather than in
the API process.

## Execution and approvals

- Local Windows defaults in `server/config/secrets.env` are
  `SMOLAGENTS_DOCKER_PORT=8888`,
  `SMOLAGENTS_DOCKER_NETWORK=ai-enterprise-smolagents-search`, and
  `SMOLAGENTS_SEARXNG_URL=http://searxng:8080`. `start-dev.ps1` starts OPA and
  SearXNG, creating the network used by the executor.
- For this host-native Windows launcher, leave `DOCKER_HOST` and
  `SMOLAGENTS_DOCKER_BIND_HOST` unset: Docker SDK uses Docker Desktop's default
  endpoint, and the code binds the Jupyter port to loopback. Containerized chat
  deployments need an explicitly reachable, TLS-protected Docker daemon as
  described below.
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
- smolagents' Docker executor uses a Jupyter Kernel Gateway port. On Windows,
  the `start-dev.ps1` host process uses Docker Desktop's default named-pipe
  endpoint and binds that port to `127.0.0.1`; leave `DOCKER_HOST` unset for
  this local mode. If the chat service itself runs in a container or in
  production, configure `DOCKER_HOST` to a dedicated/restricted TLS-protected
  Docker daemon and set `SMOLAGENTS_DOCKER_BIND_HOST` to an address reachable
  from the chat service.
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

The repository's own unit tests are separate from generated-code execution.
Run the relevant backend tests from `server/`:

```powershell
$env:PYTHONPATH = ".;src"
uv run python -m pytest tests/test_python_code_tools.py tests/test_orchestrator.py -q
```

For deployment, run the project test suite in an isolated CI/test container
without application secrets and with network disabled unless a test explicitly
requires a disposable test dependency.
