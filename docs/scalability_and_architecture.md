# Architecture and Scalability

## Current implementation

The application uses a browser-facing Flask/Socket.IO gateway and separate
FastAPI services for authentication, chat, RAG, Markdown generation, document
ingestion, and evaluation. Docker Compose provides the local development stack;
the supported production packaging is a Helm chart in
`deploy/helm/ai-enterprise-assistant`.

The Helm chart deploys:

- a React frontend and Flask/Socket.IO gateway;
- authentication, chat, RAG, Markdown generation, ingestion, and optional
  evaluation services;
- a dedicated Temporal worker;
- smolagents CodeAgent integration, using a separately managed Docker daemon
  for isolated code execution;
- Kubernetes Services, ingress, startup/readiness/liveness probes, rolling
  update settings, resource requests and limits, and an optional CPU HPA for
  the gateway;
- a pre-install/pre-upgrade PostgreSQL initialization Job.

Application pods do not include PostgreSQL, Redis, Neo4j, S3-compatible object
storage, or Temporal. Those dependencies must be external and reachable from
the cluster. The chart does not create or operate them.

## Runtime behavior

### Gateway and real-time traffic

The gateway uses a stable `FLASK_SECRET_KEY` for signed session data. Helm
requires `backend.existingSecret` and reads this key from it.

Flask-SocketIO uses Redis as its cross-replica message queue. Redis is therefore
required for shared real-time events across gateway replicas. The gateway and
service workloads use health probes, and deployment defaults use rolling
updates with zero unavailable pods and a 60-second termination grace period.

Ingress must support WebSockets for `/socket.io` traffic. The chart provides
ingress annotations for proxy timeout settings, but it does not configure
provider-specific load-balancer behavior or session affinity.

### Task state and background work

The FastAPI microservice base stores task status in Redis and returns HTTP 202
from its `/execute` routes. Redis status is shared across replicas, and the
previous `FakeRedis` fallback has been removed. Unavailable Redis is reported
as an unhealthy task-tracking dependency.

The implementation also uses FastAPI `BackgroundTasks` inside service processes.
This status store is durable in Redis, but the background execution is still
process-local; a pod restart can interrupt that execution. HTTP 202 must not
be interpreted as restart-safe acceptance for these paths.

### Durable document workflows

Document extraction, ingestion, and batch deletion use Temporal workflows:

- `document-ingestion-workflow`;
- `document-batch-delete-workflow`;
- `document-extraction-workflow`;
- `evaluation-workflow`.

Temporal activities submit work to the Markdown maker or ingestor microservice,
poll its Redis-backed status with heartbeats, and apply retries. A dedicated
Temporal worker deployment runs these workflows and activities.

The extraction and ingestion activities still execute the underlying microservice
work through FastAPI `BackgroundTasks`, so a restart of those service pods can
interrupt the in-process portion even though Temporal retains and retries the
workflow state. The evaluation workflow is registered in the worker process,
but its `run_evaluation_activity` implementation is not currently registered
as an activity in `worker.py`.

Document and ingestion APIs require `TEMPORAL_ENABLED=true` and a running
Temporal worker. The chart enables this setting for the worker and configures
the Temporal address and namespace for application workloads.

The Docker Compose Temporal server is for development. Production requires a
separate production Temporal deployment, such as Temporal Cloud or a
separately operated production cluster.

### Database initialization

The Helm migration Job runs `DB_initialization.py` before Helm installs or
upgrades application workloads. It uses SQLAlchemy table initialization and is
not a versioned migration system.

## Scaling model

Scale application components independently:

- gateway replicas share Redis for Socket.IO events and require the stable
  session key;
- frontend replicas serve the static application;
- chat, RAG, auth, Markdown, ingestion, and optional evaluation replicas scale
  according to measured traffic and resource profiles;
- Temporal workers scale independently by task-queue backlog and task latency.

The chart has an optional CPU HPA for the gateway. It does not currently
provide worker autoscaling or queue-depth-based autoscaling for the other
services.

One shared backend image is used by the gateway and FastAPI service roles.
Splitting service-specific images would reduce dependency size and release
coupling, but is not required for the current Kubernetes packaging.

## Production remaining work

Complete these items before relying on the system in production:

1. Move remaining process-local `BackgroundTasks` paths to durable Temporal
   activities or another durable queue. Document ingestion has a Temporal
   workflow layer, but its Markdown services still execute work locally.
2. Provision and operate production Temporal with separate task queues,
   retries, backups, namespace isolation, and recovery procedures.
3. Add a versioned database migration process. Replace or wrap the
   `create_all` pre-install/pre-upgrade Job and test schema upgrades and
   rollbacks.
4. Load-test multiple gateway replicas, WebSocket reconnects, ingress behavior,
   Redis capacity, and database connection pools.
5. Test backups and restores for PostgreSQL, Redis persistence (if used),
   Neo4j, object storage, and Temporal.
6. Monitor and alert on gateway health, application latency and errors,
   Redis availability, database and object-store capacity, Temporal queue depth,
   worker failures, and task latency.
7. Add external queue/worker autoscaling when production data shows that CPU
   scaling is insufficient.

The CodeAgent must use a dedicated/restricted Docker daemon, not the node's
unrestricted socket. Validate the Docker API boundary, published Jupyter port
reachability, per-job limits, cleanup, and egress controls before enabling code
execution in a cluster. The sandbox network should have outbound masquerading
disabled and reach only SearXNG, but enforce egress with daemon/firewall rules
as well. Firewall host-gateway access and protect the Docker API with
TLS/authentication.

## Release requirements

Every production release should use immutable, versioned application images,
a private values file, an external Kubernetes Secret,
TLS ingress, resource sizing, database backup verification, staging upgrades,
and a reviewed rollback/recovery procedure.
