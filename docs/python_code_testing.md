# Python Code Agent and Testing

The code specialist is implemented with Hugging Face `smolagents.CodeAgent` and
OpenRouter. Its Python actions run through smolagents' `DockerExecutor`. When
CodeAgent web search is enabled by deployment and allowed for the user, the
agent gets an smolagents-compatible adapter to the application's SearXNG
service. Generated tests and requested code execution run as actions in the
same Docker-backed kernel, rather than in the API process.

## Execution and approvals

- Local Compose enables CodeAgent by default and starts a separate
  `docker:dind` daemon plus a sandbox-image/network initializer as chat
  dependencies. The Docker API uses generated client TLS certificates on a
  private Compose network; no Docker socket or daemon port is mounted/published
  to the host. Compose pins the local executor settings to
  `SMOLAGENTS_DOCKER_PORT=8888`,
  `SMOLAGENTS_DOCKER_NETWORK=ai-enterprise-smolagents-search`, and
   `SMOLAGENTS_DOCKER_BIND_HOST=172.30.253.10`.
  - Local Compose also pre-warms one idle Jupyter executor at chat-service
    startup. When a run leases it, the service starts a clean replacement in
    the background; the leased container is destroyed after that single run.
    This uses one extra sandbox's memory while a task is active. Set
    `SMOLAGENTS_DOCKER_WARM_POOL_ENABLED=false` to disable startup warming.
    The pool uses the configured gateway port and the next port for its
    replacement, so both must be available on the sandbox daemon.
  If the default `172.30.253.0/24` control subnet overlaps a local network, set
  `SMOLAGENTS_CONTROL_SUBNET` and choose a matching `SMOLAGENTS_DOCKER_BIND_HOST`.
- Generated-code containers use a separate Docker bridge with IP masquerading
  disabled. The sandbox has no normal NAT path, but Docker Desktop networking
  is not a hard egress boundary; enforce host firewall rules as well. The
  CodeAgent's SearXNG tool is disabled in local Compose; the chat's ordinary
  authorized web-search specialist remains separate. The daemon itself has
  outbound connectivity for pulling/building the sandbox image; generated code
  containers are attached only to the dedicated, non-masquerading bridge.
- This Compose sandbox is for local development on Docker Desktop's isolated
  Linux VM only. The daemon container uses `privileged: true` as required by
  Docker-in-Docker; do **not** run this configuration on a shared/native Linux
  production host. Docker Desktop networking is not a complete hostile-code
  boundary; retain host firewall protections and do not put secrets in generated
  workspaces.
- Production Helm deployments remain disabled by default and require the
  existing `codeAgent.securityValidated=true` review gate plus a separately
  managed, restricted Docker daemon. Set `DOCKER_HOST` through a protected
  Secret and configure the TLS client certificate, gateway bind address, port,
  and inner sandbox network. Never mount a node's unrestricted Docker socket
  into an application pod.
- Starting a CodeAgent task requires explicit chat-scoped approval. Approval is
  bound to the user, chat, bounded workspace, task, search permission, executor,
  and action-step limit.
- The sandbox image uses pinned direct Python dependencies on a minimal Python base image.
  The execution container has a read-only root filesystem, dropped Linux
  capabilities, no-new-privileges, and a temporary writable directory. The
  daemon service is additionally capped at 4 GiB, 2 CPUs, and 512 PIDs. Use a
  dedicated production sandbox daemon and validate cgroup and network enforcement
  before enabling it there.
- The OpenRouter key remains in the chat service and is not forwarded to the
  execution container.
- In deployments that enable CodeAgent search, the search adapter should call
  only the application's SearXNG endpoint. Keep the sandbox network separate
  from the Docker API network and enforce outbound restrictions at the daemon
  host/firewall; Docker bridge settings alone do not guarantee egress isolation
  on Docker Desktop. Also firewall host-gateway access. Search results and code
  output are untrusted data.
- smolagents' Docker executor uses a Jupyter Kernel Gateway port.
  `SMOLAGENTS_DOCKER_PORT` defaults to `8888`; choose a unique port per service
  process. `SMOLAGENTS_DOCKER_NETWORK` defaults to the dedicated Compose network
  `ai-enterprise-smolagents-search` inside the dedicated sandbox daemon. When
  CodeAgent search is enabled, `SMOLAGENTS_SEARXNG_URL` must resolve from that
  executor network. Protect the Docker API with TLS/authentication and keep it
  unreachable from the sandbox network and untrusted clients.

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
