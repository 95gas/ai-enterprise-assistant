# Architecture & Scalability Recommendations

This document describes a practical path to make `ai-enterprise-assistant`
easier to deploy and scale. It is a recommendation based on the current
repository, not a claim that the production deployment is already implemented.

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
  Redis for task tracking, with an in-memory FakeRedis fallback. In-process
  work and state are not a durable queue: process restarts or multiple
  application replicas can lose work or make task status inconsistent.
- Temporal is present, but the Compose configuration starts its development
  server with a local database file. That is suitable for development, not a
  production high-availability deployment.
- The Compose configuration uses one backend image for multiple service roles,
  while `server/pyproject.toml` contains a large shared dependency set. This
  increases image size and couples otherwise independent service releases.
- The Compose client starts Vite's development server, and backend services
  publish individual host ports. This is convenient locally but is not a
  production ingress/load-balancer arrangement.
- `server/app.py` generates the Flask session signing key with
  `os.urandom(24)` during application creation. Replicas need a stable,
  securely configured shared key; otherwise sessions will not be consistent
  across instances and can be invalidated on restart.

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

- If the team already operates Kubernetes or needs multi-node scheduling and
  workload autoscaling, package the services as a Helm chart with documented
  values and production examples.
- If the deployment is on AWS and the team wants less Kubernetes operations,
  an ECS/Fargate deployment is a reasonable alternative.
- Keep Compose for local development and small single-host deployments, and
  label its dev-only components and defaults clearly.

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
