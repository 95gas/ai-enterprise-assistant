# Architecture and Scalability

## Current implementation

The application uses separate FastAPI services for authentication, chat,
knowledge/document APIs, Markdown generation, document ingestion, realtime
delivery, and evaluation. Docker Compose provides the local development stack;
the supported production packaging is a Helm chart in
`deploy/helm/ai-enterprise-assistant`.

The Helm chart deploys:

- a React frontend and authentication, chat, knowledge, realtime, Markdown,
  ingestion, and optional evaluation services;
- a dedicated Temporal worker;
- smolagents CodeAgent integration, using a separately managed Docker daemon
  for isolated code execution;
- Kubernetes Services, ingress, startup/readiness/liveness probes, rolling
  update settings, and resource requests and limits;
- a pre-install/pre-upgrade PostgreSQL initialization Job.

Application pods do not include PostgreSQL, Redis, Neo4j, S3-compatible object
storage, or Temporal. Those dependencies must be external and reachable from
the cluster. The chart does not create or operate them.

## Runtime behavior

### Real-time traffic

`realtime-service` owns browser Socket.IO connections and validates the same
HttpOnly JWT cookie used by the chat and knowledge APIs. Chat and document
workers publish events through the shared Redis Socket.IO manager; they do not
own browser connections. Configure `SOCKETIO_ALLOWED_ORIGINS` to the deployed
frontend origins. Services use health probes, and deployment defaults use
rolling updates with zero unavailable pods and a 60-second termination grace
period.

Ingress must support WebSockets for `/socket.io` traffic. The frontend now uses
WebSocket-only Socket.IO transport, avoiding polling's sticky-session
requirement. The chart provides ingress proxy timeout annotations, but does not
configure provider-specific load-balancer behavior.

### Task state and background work

The Markdown-maker and ingestor no longer accept `/execute` jobs into
FastAPI `BackgroundTasks` or maintain a separate Redis task-status queue. They
run dedicated Temporal activity pollers on `ask-md-maker` and `ask-md-ingestor`.
New document work is queued through Temporal workflows. Issuer-protected
synchronous HTTP adapters remain only for older Temporal workflow histories and
never spawn local background work.

### Durable document workflows

Document extraction, ingestion, and batch deletion use Temporal workflows:

- `document-ingestion-workflow`;
- `document-batch-delete-workflow`;
- `document-extraction-workflow`;
- `evaluation-workflow`.

The orchestration worker runs the workflows; service-bound workers execute the
extraction, ingestion, and deletion activities. If a service pod stops, Temporal
retains the pending activity and retries it when a worker is available. Activity
execution is at-least-once: document writes/deletes must remain idempotent, and
restore/failure rehearsals should verify that invariant. Evaluation async
endpoints also start registered Temporal activities and expose workflow status.
New uploads are written to their durable S3 `original/` object before the workflow
starts. Extracted markdown pages are persisted to S3 before extraction completes;
workers restore source and markdown files to temporary local storage as needed.

Document and ingestion APIs require `TEMPORAL_ENABLED=true` and a running
Temporal worker. The chart enables this setting for the worker and configures
the Temporal address and namespace for application workloads.

The Docker Compose Temporal server is for development. Production requires a
separate production Temporal deployment, such as Temporal Cloud or a
separately operated production cluster.

### Database initialization

The Helm migration Job runs `DB_initialization.py` (Alembic `upgrade head`)
before installing or upgrading application workloads. The Compose stack has a
one-shot migration service. Application startup verifies a migration revision
and no longer creates tables.

## Scaling model

Scale application components independently:

- realtime replicas share Redis for Socket.IO events and scale with concurrent
  connections and event volume;
- frontend replicas serve the static application;
- chat, knowledge, auth, Markdown, ingestion, and optional evaluation replicas scale
  according to measured traffic and resource profiles;
- Temporal workers scale independently by task-queue backlog and task latency.

The chart does not currently provide worker autoscaling or queue-depth-based
autoscaling for services.

The chart uses a shared backend image assembled with each service's own locked
dependencies and source; each workload still scales independently.

## Production remaining work

Complete these items before relying on the system in production:

1. Provision and operate production Temporal with separate task queues,
   retries, backups, namespace isolation, and recovery procedures. Test that
   retrying document writes/deletes after worker or service termination is safe.
2. Exercise Alembic upgrades/downgrades against anonymized production-like
   PostgreSQL data; the repository includes a tested baseline migration, but
   the initial rollout still needs an operator-reviewed backup and rehearsal.
3. Load-test multiple realtime replicas, WebSocket reconnects, ingress behavior,
   Redis capacity, and database connection pools.
4. Test backups and restores for PostgreSQL, Redis persistence (if used),
   Neo4j, object storage, and Temporal.
5. Monitor and alert on realtime-service health, application latency and errors,
   Redis availability, database and object-store capacity, Temporal queue depth,
   worker failures, and task latency.
6. Add external queue/worker autoscaling when production data shows that CPU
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
