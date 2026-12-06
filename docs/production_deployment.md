# Production Deployment Guide

This guide covers production deployment on Google Cloud, AWS, and Microsoft
Azure, plus the Docker image and Kubernetes workflow used by all three. The
repository includes a Helm chart at
[`deploy/helm/ai-enterprise-assistant`](../deploy/helm/ai-enterprise-assistant);
use it to deploy the application workloads to a managed Kubernetes cluster.

> **Production boundary:** Docker Compose is intended for local development
> and single-host use, not as a highly available production platform. The Helm
> chart deploys application workloads only. It does not install or operate the
> databases, object storage, Redis, or Temporal. Provision and operate those
> dependencies separately, preferably as managed services.

## 1. Production architecture and prerequisites

The chart deploys the frontend, domain API microservices, a dedicated
Socket.IO service, and a Temporal worker. Before installing it, provide:

- A supported Kubernetes cluster and an ingress controller/load balancer with
  a DNS name and TLS certificate.
- A container registry reachable by the cluster.
- Durable PostgreSQL, Redis, Neo4j, S3-compatible object storage, and a
  production Temporal cluster or Temporal Cloud namespace.
- A Kubernetes namespace and a private Helm values file containing the
  environment-specific image names/tags, service endpoints, ingress host/TLS
  settings, and resource sizing.

The application currently expects PostgreSQL, Redis, Neo4j, and an
**S3-compatible** object-storage API. Do not assume that a provider's native
blob/object service is API-compatible just because it stores objects. Use a
compatible endpoint or a verified adapter, and test upload, download, and
deletion before production. Temporal is a separate dependency; the chart does
not deploy a Temporal server.

### Local Kubernetes smoke test

You can test the Helm deployment locally with a single-node Kubernetes
environment such as Kubernetes in Docker Desktop. Enable Kubernetes in Docker
Desktop, then confirm that the cluster is selected and ready:

```bash
kubectl config get-contexts
kubectl config use-context docker-desktop
kubectl get nodes
```

Install Helm if it is not already available. Build or publish the backend and
frontend images as described below, and make
their repositories and tags available in a local values file. Docker Desktop
clusters can use locally built images depending on the cluster/image-store
configuration; otherwise push the images to a registry accessible from the
cluster.

The chart still requires reachable PostgreSQL, Redis, Neo4j, S3-compatible
storage, and Temporal services for a functional test. These can be temporary
local services or test instances; configure their reachable addresses in the
values file. Create a test Secret in the cluster namespace, as described in
[Configure secrets and Helm values](#4-configure-secrets-and-helm-values), and
do not reuse production credentials.

Validate and install the chart:

```bash
helm lint deploy/helm/ai-enterprise-assistant \
  --values path/to/local-values.yaml
helm upgrade --install askme deploy/helm/ai-enterprise-assistant \
  --namespace askme --create-namespace \
  --values path/to/local-values.yaml
kubectl --namespace askme get deployments,pods,services
```

The chart does not install its infrastructure dependencies, so application
pods may remain unhealthy until their endpoints and credentials are configured
and reachable. This smoke test is for development only; it does not validate
production capacity, availability, or security.

## 2. Build and publish Docker images

Build immutable, versioned images from the repository root. Prefer a release
version or commit SHA rather than `latest`. The production build Compose file
builds the backend runtime image and the static Nginx frontend image; it does
not start application containers or production dependencies:

The backend runtime is configured with CPU-only PyTorch wheels. For GPU-backed
inference, switch the PyTorch source to a CUDA-compatible wheel and validate it
against the GPU node's driver/runtime before publishing the image.

```bash
BACKEND_IMAGE=REGISTRY/ai-enterprise-assistant-backend:TAG \
FRONTEND_IMAGE=REGISTRY/ai-enterprise-assistant-frontend:TAG \
docker compose --file docker/docker-compose.production-build.yml build
docker push REGISTRY/ai-enterprise-assistant-backend:TAG
docker push REGISTRY/ai-enterprise-assistant-frontend:TAG
```

On PowerShell, set the two image variables before building:

```powershell
$env:BACKEND_IMAGE = "REGISTRY/ai-enterprise-assistant-backend:TAG"
$env:FRONTEND_IMAGE = "REGISTRY/ai-enterprise-assistant-frontend:TAG"
docker compose --file docker/docker-compose.production-build.yml build
docker push $env:BACKEND_IMAGE
docker push $env:FRONTEND_IMAGE
```

For local development, use `docker/docker-compose.yml`; it runs a Vite dev
server and development-oriented infrastructure. Do not use that stack as a
production deployment. Production runtime and infrastructure are described in
the Helm workflow below.

Use your cloud registry's authentication method; prefer workload/managed
identity for the cluster's image pulls rather than long-lived registry
passwords. If the cluster cannot use identity-based pulls, configure
`backend.imagePullSecrets` in the Helm values and rotate the credential.

### Registry login examples

These commands assume that the registry and repositories already exist. Follow
the provider documentation to create them and grant least-privilege push and
pull access.

**Google Artifact Registry**

```bash
gcloud auth configure-docker REGION-docker.pkg.dev
```

Use an image name such as
`REGION-docker.pkg.dev/PROJECT/REPOSITORY/ai-enterprise-assistant-backend:TAG`.

**Amazon Elastic Container Registry (ECR)**

```bash
aws ecr get-login-password --region REGION |
  docker login --username AWS --password-stdin ACCOUNT_ID.dkr.ecr.REGION.amazonaws.com
```

Use an image name such as
`ACCOUNT_ID.dkr.ecr.REGION.amazonaws.com/ai-enterprise-assistant-backend:TAG`.

**Azure Container Registry (ACR)**

```bash
az acr login --name REGISTRY_NAME
```

Use an image name such as
`REGISTRY_NAME.azurecr.io/ai-enterprise-assistant-backend:TAG`.

## 3. Connect to the managed Kubernetes cluster

Create the cluster using your organization's reviewed infrastructure-as-code
or cloud console process. Configure private networking, identity/RBAC, node
capacity, upgrades, and availability zones to match your availability and
compliance requirements. Then obtain cluster credentials:

**Google Kubernetes Engine (GKE)**

```bash
gcloud container clusters get-credentials CLUSTER_NAME \
  --region REGION --project PROJECT_ID
```

**Amazon Elastic Kubernetes Service (EKS)**

```bash
aws eks update-kubeconfig --region REGION --name CLUSTER_NAME
```

**Azure Kubernetes Service (AKS)**

```bash
az aks get-credentials --resource-group RESOURCE_GROUP \
  --name CLUSTER_NAME
```

Check that `kubectl` is pointed at the intended production cluster before
creating resources:

```bash
kubectl config current-context
kubectl get nodes
```

Use the cloud provider's supported ingress/load-balancer and certificate
integration, or an approved ingress controller with cert-manager. Configure
the chart's `ingress.className`, `ingress.hosts`, `ingress.tls`, and any
controller-specific annotations in the private values file. The chart routes
web traffic through its frontend service, which sends chat, knowledge, and
Socket.IO requests to their owning services.

## 4. Configure secrets and Helm values

Create the namespace and a Kubernetes Secret before installation. The Secret
must include `JWT_SECRET` and `SECRET`, plus the passwords,
provider API keys, and other credential variables required by the enabled
services. Example (replace the placeholder values locally; do not commit
the resulting command or secret file):

```bash
kubectl create namespace askme
kubectl --namespace askme create secret generic ai-enterprise-assistant-secrets \
  --from-env-file=path/to/private-secrets.env
```

Use a cloud secret manager and an approved Kubernetes secret integration when
available. Kubernetes Secrets are not automatically encrypted merely because
they are base64-encoded; enable encryption at rest and restrict access with
RBAC. Never put secrets in Helm values committed to Git, image layers, shell
history, or CI logs.

Set `backend.existingSecret` to the Secret name. The chart references only each
service's explicit `secretKeys` and `optionalSecretKeys`; it does not inject
the complete Secret into pods. Set `productionMode: true` and
`backend.env.APP_ENV: production` in the private values file. Supply SHA-256
image digests for backend, frontend, and OPA. Enable NetworkPolicy and define
egress rules for the specific managed dependencies and model providers used by
the deployment. Put non-secret connection
settings under `backend.env`, including the external service hostnames and
ports, `TEMPORAL_ENABLED`, and any service-specific settings. Configure the
Temporal address and namespace under `temporal`. Set the backend, frontend,
  and immutable tags in the private values file. The chart's defaults are examples, not production
credentials or sizing.
Provision a separate high-entropy `TEMPORAL_ACTIVITY_JWT_SECRET` for the
orchestration worker and document activity services; do not reuse the public
user-token signing key.
If the evaluation service is enabled, include `EVALUATION_API_KEY` in the
Secret; production requests to non-health evaluation routes require the
`X-Evaluation-API-Key` header.

For optional Google Workspace access, put `GOOGLE_OAUTH_CLIENT_ID`,
`GOOGLE_OAUTH_CLIENT_SECRET`, `GOOGLE_WORKSPACE_REDIRECT_URI`, and the stable
`GOOGLE_WORKSPACE_TOKEN_ENCRYPTION_KEY` in the backend Secret, and set
`ENABLE_GOOGLE_WORKSPACE=true` in backend environment values. Ensure the chat
service receives these settings and the encryption key. Its containers must be
able to launch `uvx workspace-mcp` and reach Google's OAuth and Workspace APIs.
For multiple chat replicas, configure shared HITL storage with
`HITL_REDIS_URL` so approval requests can be resolved across pods.
Follow the [Google Workspace Integration guide](google_workspace_integration.md)
for redirect URI, OAuth consent, scope, and key-rotation details.

The chart's optional document-staging volume uses an existing PVC. A claim
mounted by multiple pods/nodes must support the required ReadWriteMany access
mode. Prefer durable object storage for documents rather than pod-local storage.

The smolagents CodeAgent requires a dedicated Docker daemon reachable through
`DOCKER_HOST`. Configure that endpoint in the backend Secret, and set
`SMOLAGENTS_DOCKER_BIND_HOST`, `SMOLAGENTS_DOCKER_PORT`,
`SMOLAGENTS_DOCKER_NETWORK`, and `SMOLAGENTS_SEARXNG_URL` so the chat pod can
reach the DockerExecutor's Jupyter Kernel Gateway port and the sandbox can
reach only the authorized SearXNG service. The configured Docker bridge should
disable IP masquerading, but do not rely on that alone for egress isolation.
Enforce firewall restrictions on the dedicated Docker daemon and firewall
host-gateway access. The network must exist on the dedicated Docker daemon. Do
not mount the node's unrestricted Docker
socket into application pods; protect the Docker API with TLS/authentication
and firewall host-gateway access from sandbox containers.

## 5. Install and verify

From the repository root, render and lint the chart before deploying:

```bash
helm lint deploy/helm/ai-enterprise-assistant \
  --values path/to/private-values.yaml
helm template askme deploy/helm/ai-enterprise-assistant \
  --namespace askme --values path/to/private-values.yaml
```

Then install or upgrade:

```bash
helm upgrade --install askme deploy/helm/ai-enterprise-assistant \
  --namespace askme --create-namespace \
  --values path/to/private-values.yaml
```

Check the rollout and application logs, then test the public HTTPS endpoint,
login, a representative chat request, document upload/ingestion, and WebSocket
updates:

```bash
kubectl --namespace askme get deployments,pods,services,ingress
kubectl --namespace askme rollout status deployment/askme-chat-service
kubectl --namespace askme rollout status deployment/askme-knowledge-service
kubectl --namespace askme rollout status deployment/askme-realtime-service
```

The command above uses the chart's default release and chart names; if you set
`fullnameOverride` or use another Helm release name, use the generated
Deployment names shown by `kubectl get deployments`.

The Helm pre-install/pre-upgrade hook runs Alembic migrations. Back up the
database and review schema changes before upgrades. The baseline migration
handles missing tables and records the initial revision for existing
`create_all` databases, but it does not fix drift in existing columns or
constraints. Roll back application releases with Helm only after confirming
database compatibility; use a tested migration downgrade or restore plan for
schema changes. Before the first rollout of service-bound Temporal activity
queues, stop new document submissions and let existing workflows drain. The
workflow version marker and synchronous compatibility adapters support old
histories, but rehearse mixed-version worker rollout and rollback in staging.

## 6. Provider service mapping

Use the provider's managed services where they satisfy the application's
protocol and operational requirements. Names below are examples; availability
and feature compatibility vary by region and service tier.

| Requirement | Google Cloud | AWS | Microsoft Azure |
| --- | --- | --- | --- |
| Kubernetes | Google Kubernetes Engine (GKE) | Elastic Kubernetes Service (EKS) | Azure Kubernetes Service (AKS) |
| Container registry | Artifact Registry | Elastic Container Registry (ECR) | Azure Container Registry (ACR) |
| PostgreSQL | Cloud SQL for PostgreSQL | RDS for PostgreSQL | Azure Database for PostgreSQL |
| Redis-compatible cache | Memorystore for Redis | ElastiCache for Redis/Valkey | Azure Managed Redis or another supported Redis-compatible service |
| Neo4j | Neo4j Aura or a separately operated compatible service | Neo4j Aura or a separately operated compatible service | Neo4j Aura or a separately operated compatible service |
| S3-compatible object storage | A verified S3-compatible endpoint/service | Amazon S3 | A verified S3-compatible endpoint/service |
| Temporal | Temporal Cloud or a separately operated production cluster | Temporal Cloud or a separately operated production cluster | Temporal Cloud or a separately operated production cluster |
| Secrets | Secret Manager with an approved Kubernetes integration | Secrets Manager with an approved Kubernetes integration | Key Vault with an approved Kubernetes integration |

Review network routes, TLS, identity, connection limits, backups, restore
procedures, encryption, and regional availability for every managed dependency.
Do not expose database, cache, graph, or Temporal ports publicly unless a
specific, secured connectivity design requires it.

## 7. Operations and production readiness

- Enable TLS and secure DNS; restrict cluster and service access to the
  required networks and identities.
- Keep Redis reachable by auth and realtime services: login attempts are
  rate-limited by IP and repeated invalid credentials trigger a temporary
  account/IP lockout. Authentication fails closed if the throttle store is
  unavailable. Configure Redis persistence/HA and set appropriate
  `LOGIN_*` limits for the expected login volume.
- Configure database backups and regularly test restores. Set connection
  limits and pool sizes to account for every backend replica.
- Monitor workload health, latency, errors, resource use, queue depth, and
  dependency availability. Set alerts and test incident/restore procedures.
- Centralize structured `audit_event` records for document authorization and
  HITL decisions. Configure access-controlled retention; audit metadata avoids
  prompt/tool argument contents but includes actor and document/request IDs.
- Set resource requests and limits for each workload. Scale stateless API and
  realtime services only after validating replica-safety and external
  dependency capacity. The chart does not configure worker autoscaling from
  Temporal backlog.
- Document processing is queued and retried by Temporal workers; exercise
  worker/service restarts to verify idempotent writes and deletes before launch.
- Keep CodeAgent execution disabled until the dedicated Docker daemon, secure
  Docker API connection, published Jupyter port, sandbox resource limits, and
  internal SearXNG-only network have been validated. Firewall host-gateway
  access from sandbox containers and test cleanup under failure/cancellation.
- Pin and scan base images and dependencies, use a controlled release process,
  and test upgrades in a staging environment before production.

For chart-specific configuration and remaining application caveats, see the
[Helm deployment README](../deploy/helm/ai-enterprise-assistant/README.md).
For the implemented runtime model, scaling behavior, and unresolved production
work, see [Architecture and Scalability](scalability_and_architecture.md).
For local Docker Compose operations, see
[Deployment, Observability & Testing](deployment_observability_testing.md).

## Provider documentation

- [Google Kubernetes Engine](https://cloud.google.com/kubernetes-engine/docs)
- [Google Artifact Registry Docker authentication](https://cloud.google.com/artifact-registry/docs/docker/authentication)
- [Amazon EKS](https://docs.aws.amazon.com/eks/latest/userguide/what-is-eks.html)
- [Amazon ECR authentication](https://docs.aws.amazon.com/AmazonECR/latest/userguide/registry_auth.html)
- [Azure Kubernetes Service](https://learn.microsoft.com/azure/aks/)
- [Azure Container Registry authentication](https://learn.microsoft.com/azure/container-registry/container-registry-authentication)
