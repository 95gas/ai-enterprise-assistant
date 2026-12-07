# Helm deployment

This chart deploys the frontend, domain API services, a dedicated realtime
Socket.IO service, and a separate Temporal worker. Code-agent execution uses smolagents' DockerExecutor
and a separately managed Docker daemon. It intentionally
does **not** install databases or
Temporal: configure durable external PostgreSQL, Redis, Neo4j, S3-compatible
object storage, and a production Temporal cluster before installing the chart.
This keeps state out of replaceable application pods and avoids choosing
additional databases for the project.

## Build and publish application images

Build both images from the repository root and push them to a registry visible
to the Kubernetes cluster:

```sh
docker build -f docker/services/Dockerfile -t REGISTRY/ai-enterprise-assistant-backend:TAG .
docker push REGISTRY/ai-enterprise-assistant-backend:TAG
docker build -f docker/client/Dockerfile.production -t REGISTRY/ai-enterprise-assistant-frontend:TAG .
docker push REGISTRY/ai-enterprise-assistant-frontend:TAG
```

Set those repositories and immutable tags in a private Helm values file. Create
the referenced Kubernetes Secret in the target namespace before installation.
It must contain the keys listed under each enabled service's `secretKeys` and
any configured `optionalSecretKeys`. The chart uses individual `secretKeyRef`
entries; no backend pod receives the whole Secret. Never put secret values in
Helm values, image layers, or source control.
Use a dedicated high-entropy `TEMPORAL_ACTIVITY_JWT_SECRET` shared only with
the orchestration worker and the two document activity services; do not reuse
`JWT_SECRET` for those internal compatibility adapters.

Use `backend.env` for non-secret connection settings, for example
`POSTGRES_HOST`, `POSTGRES_PORT`, `POSTGRES_DB`, `POSTGRES_USER`, `REDIS_HOST`,
`REDIS_PORT`, `NEO4J_URL`, `NEO4J_USERNAME`, `S3_URL`, `TEMPORAL_ENABLED`, and
`SEARXNG_URL`. Configure Temporal's address and namespace under `temporal` in
Helm values. Put passwords in
the Kubernetes Secret. Update all endpoints to the actual managed-service DNS
names; the chart does not create services for these dependencies. Keep
`DATABASE_URL` optional only when all `POSTGRES_*` connection components are
configured through non-secret environment values.

For production, set `productionMode: true`, `backend.env.APP_ENV: production`,
and provide immutable OCI digests for backend, frontend, and OPA images. Enable
`networkPolicy.enabled` and populate `networkPolicy.additionalEgress` with
explicit private dependency destinations (PostgreSQL, Redis, Neo4j, object
storage, Temporal, model providers, and approved integrations). Production
mode rejects missing image digests and network-policy configuration.

The chart also deploys an internal OPA service and injects its `OPA_URL` into
backend pods. OPA loads `files/rbac.rego` from the chart's policy ConfigMap; keep
this packaged copy in sync with the canonical `config/opa/rbac.rego`.
The Python test suite checks that the two copies match. OPA is not exposed via
Ingress or a public Service, and backend authorization fails closed if the
service is unavailable.

## Install

Create a namespace and install the chart after building/pushing the images and
preparing the Secret and values file:

```sh
helm upgrade --install askme deploy/helm/ai-enterprise-assistant \
  --namespace askme --create-namespace \
  --values path/to/private-values.yaml
```

The pre-install/pre-upgrade Job runs `alembic upgrade head` before application
rollout. The initial revision safely creates missing tables and baselines the
legacy `create_all` schema. Review and back up existing data before the first
migration; do not use a schema downgrade as a substitute for restoring data.

Enable ingress and configure the hostname/TLS in the private values file.
Ingress sends browser traffic to the static frontend; its Nginx configuration
routes chat APIs to `chat-service`, document and retrieval APIs to
`knowledge-service`, and WebSocket `/socket.io` traffic to `realtime-service`.
Set `realtime.allowedOrigins` to the exact frontend origins. Services use Redis
for cross-replica Socket.IO messaging. Scale API and realtime
services by their component replica settings.
Worker autoscaling is intentionally not enabled by CPU: use Temporal task-queue
backlog/latency metrics and a suitable external scaler when worker autoscaling
is needed.

`sharedStorage.existingClaim` can mount an existing shared volume at the
document-staging path for all backend pods; that PVC must support ReadWriteMany
if mounted across nodes. Keep durable documents in object storage rather than
relying on pod-local files.

The CodeAgent requires a separately managed Docker daemon. Configure `DOCKER_HOST`
through the backend Secret and `SMOLAGENTS_DOCKER_BIND_HOST`,
`SMOLAGENTS_DOCKER_PORT`, `SMOLAGENTS_DOCKER_NETWORK`, and
`SMOLAGENTS_SEARXNG_URL` through backend environment settings. The chat pod must
reach the executor's Jupyter Kernel Gateway port, and the sandbox network must
reach only the authorized SearXNG service with outbound IP masquerading
disabled. This alone does not guarantee egress isolation; enforce firewall
rules on the dedicated Docker daemon. The configured Docker network must exist
on that daemon. Do not mount the Kubernetes node's
unrestricted Docker socket into an application pod. Use a dedicated daemon,
enforce resource restrictions, protect the Docker API with TLS/authentication,
and firewall the daemon host gateway from the sandbox. Do not pass the OpenRouter
key to the sandbox.

## Operational boundary

Document extraction, ingestion, and deletion run directly as Temporal
activities on service-bound workers; the Markdown-maker and ingestor no longer
queue work in FastAPI `BackgroundTasks`. Their synchronous `/internal/execute`
adapters require a Temporal-issued token; `/execute`/`/tasks` compatibility
routes are also synchronous and restricted to the old Temporal worker during
rollout. Uploaded originals and extracted markdown pages are persisted in S3,
so a replacement worker can restore them. Temporal retains and retries work
after a pod stop; retries are at-least-once, so verify document write/delete
idempotency during failure drills.
Evaluation async requests also use Temporal and expose
`GET /evaluate/workflows/{workflow_id}` for status.

Use `helm template` and `helm lint` against this chart before installing it.
Production sizing, backups/restores, database upgrades, and Temporal HA are
owned by the corresponding infrastructure operators, not by this chart.
