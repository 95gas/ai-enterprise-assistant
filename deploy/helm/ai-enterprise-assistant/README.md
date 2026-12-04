# Helm deployment

This chart deploys the frontend, Flask/Socket.IO gateway, API services, and a
separate Temporal worker, with an opt-in isolated code runner. It intentionally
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
docker build -f docker/code-sandbox/Dockerfile -t REGISTRY/ai-enterprise-assistant-code-sandbox:TAG docker/code-sandbox
docker push REGISTRY/ai-enterprise-assistant-code-sandbox:TAG
```

Set those repositories and immutable tags in a private Helm values file. Create
the referenced Kubernetes Secret in the target namespace before installation.
It must contain `FLASK_SECRET_KEY` (stable across gateway replicas and
rollouts), `JWT_SECRET`, `SECRET`, and the credentials/API keys used by the
enabled services. Never put secret values in Helm values, image layers, or
source control.

Use `backend.env` for non-secret connection settings, for example
`POSTGRES_HOST`, `POSTGRES_PORT`, `POSTGRES_DB`, `POSTGRES_USER`, `REDIS_HOST`,
`REDIS_PORT`, `NEO4J_URL`, `NEO4J_USERNAME`, `S3_URL`, `TEMPORAL_ENABLED`, and
`SEARXNG_URL`. Configure Temporal's address and namespace under `temporal` in
Helm values. Put passwords in
the Kubernetes Secret. The chart injects that Secret into backend pods. Update
all endpoints to the actual managed-service DNS names; the chart does not
create services for these dependencies.

## Install

Create a namespace and install the chart after building/pushing the images and
preparing the Secret and values file:

```sh
helm upgrade --install askme deploy/helm/ai-enterprise-assistant \
  --namespace askme --create-namespace \
  --values path/to/private-values.yaml
```

The pre-install/pre-upgrade Job runs the existing idempotent PostgreSQL table
initialization before the application rollout. Review this behavior before
production use: it creates tables from SQLAlchemy metadata and is not a
versioned schema-migration system.

Enable ingress and configure the hostname/TLS in the private values file.
Ingress sends browser traffic to the static frontend; its Nginx configuration
proxies `/api` and WebSocket `/socket.io` traffic to the gateway. The gateway
uses Redis for cross-replica Socket.IO messaging. Scale gateway replicas with
the optional CPU HPA; scale API services by their component replica settings.
Worker autoscaling is intentionally not enabled by CPU: use Temporal task-queue
backlog/latency metrics and a suitable external scaler when worker autoscaling
is needed.

`sharedStorage.existingClaim` can mount an existing shared volume at the
document-staging path for all backend pods; that PVC must support ReadWriteMany
if mounted across nodes. Keep durable documents in object storage rather than
relying on pod-local files.

The optional code execution sandbox is disabled by default. To enable it, set
`codeSandbox.enabled=true`, provide its image, and set
`codeSandbox.existingClaim` to a ReadWriteMany PVC shared with gateway/chat
pods. The runner has a read-only root filesystem, a restricted capability set,
resource limits, and a deny-all NetworkPolicy; the cluster's CNI must enforce
NetworkPolicies for network isolation to be effective. This runner executes
untrusted generated code and should only be enabled after validating the
cluster's policy enforcement and storage isolation.

## Operational boundary

`FakeRedis` was only a development fallback, not a queue or durable store. It
has been removed; microservice task submission/status now fails explicitly if
Redis is unavailable. Redis-backed task status is shared among replicas, but
the remaining FastAPI `BackgroundTasks` work still runs inside a service
process. A pod restart can interrupt such work; use the existing Temporal
workflows for ingestion and do not treat an HTTP 202 response as durable
acceptance until those remaining execution paths have been moved fully into
Temporal activities.

Use `helm template` and `helm lint` against this chart before installing it.
Production sizing, backups/restores, database upgrades, and Temporal HA are
owned by the corresponding infrastructure operators, not by this chart.
