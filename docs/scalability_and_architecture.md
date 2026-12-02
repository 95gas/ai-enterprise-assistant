# Architecture & Scalability Recommendations

This document records the scalability direction, the Kubernetes deployment
baseline now in the repository, and the remaining work before production
reliability can be claimed.

## Recommended Direction

Keep Docker Compose as the low-friction local development and single-host
option. Add one supported production deployment path, with container images,
externalized configuration, health checks, and independently scalable
application and worker processes.

Avoid adding more microservices until service ownership and deployment
boundaries are clear. The first priorities are to remove overlapping execution
paths, make background work durable, and separate production deployment from
development defaults.

## Current Constraints

- The public application in `server/app.py` is a Flask gateway with
  Flask-SocketIO, while several internal services use FastAPI. Some existing
  documentation describes the gateway as FastAPI; keep the documentation
  aligned with the actual entry points and contracts.
- `docker/docker-compose.yml` runs the legacy `server` application alongside
  separate authentication, chat, RAG, and ingestion services. Clarify which
  process owns each capability and which routes are still needed before
  retiring or consolidating either path.
- `server/src/common/microservices/base.py` uses FastAPI `BackgroundTasks` and
  Redis for task tracking. The FakeRedis fallback has been removed; task
  submission and status now fail explicitly when Redis is unavailable. Redis
  keeps task status shared across replicas, but the in-process background
  execution is still not a durable queue and may be interrupted by a restart.
- Temporal is present, but the Compose configuration starts its development
  server with a local database file. That is suitable for development, not a
  production high-availability deployment.
- The Compose configuration uses one backend image for multiple service roles,
  while `server/pyproject.toml` contains a large shared dependency set. This
  increases image size and couples otherwise independent service releases.
- The Compose client starts Vite's development server, and backend services
  publish individual host ports. A separate static Nginx frontend image is
  available for Kubernetes.
- `server/app.py` supports a stable `FLASK_SECRET_KEY`; without it, local
  development retains the random-key fallback. Kubernetes must source the key
  from a Secret shared by all gateway replicas.

## Target Deployment Shape

```mermaid
flowchart TB
    Browser["Browser / React SPA"] --> Ingress["TLS Ingress / Load Balancer"]
    Ingress --> Gateway["Gateway replicas<br/>Flask + Socket.IO"]
    Gateway --> Chat["Chat service replicas"]
    Chat --> RAG["RAG service replicas"]
    Gateway --> State["Managed state services<br/>PostgreSQL / Redis / Neo4j / S3"]
    Chat --> State
    RAG --> State
    Gateway --> Temporal["Production Temporal"]
    Temporal --> Workers["Worker pools<br/>chat / ingestion / evaluation"]
    Workers --> State
```

Treat web/API processes and background workers as separate scaling units.
Keep application instances replaceable and stateless; keep durable data and
workflow state in shared services.

### Application and real-time traffic

- Put the browser-facing gateway behind a TLS-capable ingress or load balancer.
- Scale gateway, chat, and RAG replicas independently where measurements
  justify it.
- Configure Flask sessions with a stable secret supplied by the deployment's
  secret manager.
- Ensure ingress supports WebSockets. Use the existing Redis-backed
  Socket.IO message queue for cross-instance events, and configure session
  affinity if required by the selected Socket.IO transport.
- Add readiness and liveness checks, graceful shutdown, and appropriate
  connection and request timeouts.

### Background work

- Use Temporal for durable, long-running work instead of API-process
  background tasks.
- Run Temporal workers as separate deployments and scale them by task queue.
  Keep document parsing/embedding, chat-related work, and evaluation capacity
  independently adjustable where they have different resource profiles.
- Use queue backlog and task latency, in addition to CPU and memory, to guide
  worker scaling.
- Remove production fallbacks to process-local task state. If required shared
  infrastructure is unavailable, report the failure clearly rather than
  silently switching to ephemeral state.

### Data and infrastructure

- Use production-grade, persistent PostgreSQL, Redis, object storage, Neo4j,
  and Temporal infrastructure outside replaceable application containers.
- Define backups, restore procedures, capacity limits, and upgrade policies
  for stateful systems separately from application rollouts.
- Keep secrets out of image contents and ordinary configuration values; inject
  them through the chosen platform's secret-management mechanism.

## Deployment Packaging

Choose one production target first; do not make Kubernetes and a cloud-specific
container platform first-class targets at the same time without a concrete
need.

- The repository includes a Helm chart at
  `deploy/helm/ai-enterprise-assistant` for Kubernetes deployments.
- If the deployment is on AWS and the team wants less Kubernetes operations,
  an ECS/Fargate deployment is a reasonable alternative.
- Keep Compose for local development and small single-host deployments.

The chart deploys the frontend, gateway, API services, and Temporal worker as
separate workloads, with per-service replicas/resources, health probes, rolling
updates, optional CPU-based HPA, ingress WebSocket timeouts, an external Secret
reference, and a pre-install/pre-upgrade database initialization Job. It
expects external PostgreSQL, Redis, Neo4j, S3-compatible object storage, and
Temporal. It does not install stateful infrastructure or add a new database.
See `deploy/helm/ai-enterprise-assistant/README.md` for image, Secret, install,
and storage configuration.

The PostgreSQL Job currently calls SQLAlchemy `create_all`; it is not an
Alembic-style versioned migration system. The service roles also continue to
share one backend image and dependency environment.

## Remaining Work Before Production

- Move the remaining API-process background work into Temporal activities or
  another durable queue before relying on restart-safe task acceptance.
- Use a production Temporal deployment and validate its task queues, retries,
  backups, and recovery procedures.
- Load-test multiple gateway replicas, WebSocket reconnects, and service
  scaling against the selected ingress, Redis, and external databases.
- Establish and test backups/restores and versioned schema migrations.
- Scale Temporal workers using task-queue backlog/latency metrics rather than
  CPU-only autoscaling.

The production deployment package should provide:

- Versioned, pinned application images and environment-specific configuration.
- Ingress, TLS, WebSocket support, and internal-only service networking.
- Resource requests and limits, replica settings, and autoscaling configuration.
- Readiness/liveness probes, graceful termination, and rolling updates.
- Secret references rather than committed secret values.
- A controlled database-migration step that runs before application rollout.
- Persistent storage and backup configuration for stateful components, if
  these are self-hosted.
- A concise install, upgrade, rollback, and recovery guide.

## Suggested Implementation Phases

1. **Clarify ownership.** Map each public route and internal capability to its
   owning process. Decide which legacy gateway paths remain and correct
   architecture documentation to match.
2. **Make runtime behavior replica-safe.** Configure stable Flask session
   signing, verify Socket.IO behavior through the load balancer, and remove
   in-memory fallbacks for production task tracking.
3. **Make long-running work durable.** Move remaining long tasks to Temporal
   and deploy persistent production Temporal infrastructure with separate
   worker pools.
4. **Separate deployment artifacts.** Split service-specific dependencies and
   images where that materially reduces image size, build time, or release
   coupling. Do not split code into more services just for organizational
   neatness.
5. **Add one production deployment path.** Package the chosen target with
   production configuration, probes, migration handling, secret injection,
   autoscaling, and operational documentation.
6. **Verify scale and recovery.** Test multiple gateway replicas, websocket
   reconnects, worker restarts, queue backlog recovery, database migration,
   and rolling upgrades before relying on autoscaling.

## Success Criteria

- A new environment can be deployed from versioned artifacts and documented
  configuration without manually starting services one by one.
- Increasing gateway or worker replicas does not break sessions, task status,
  or real-time updates.
- Restarting an application or worker does not lose accepted durable work.
- Application and worker capacity can be adjusted independently, with
  observable health, queue depth, latency, and error rates.
- Stateful data has tested backup and restore procedures.
