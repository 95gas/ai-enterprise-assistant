# Oracle Cloud Always Free Deployment

This guide describes a small, single-node deployment of AskMe on an Oracle
Cloud Infrastructure (OCI) Always Free Compute instance. It focuses on a
lightweight Kubernetes installation (k3s) and the repository's Helm chart.

> **Important:** This is a single-server, best-effort deployment for development,
> demos, or low traffic. It is not highly available. The VM, its disk, and the
> databases are single points of failure. Always Free shape availability,
> quotas, and service terms can vary; confirm the current limits in your OCI
> tenancy before starting.

## What the Helm chart deploys

The chart at `deploy/helm/ai-enterprise-assistant` deploys application
workloads, including the frontend, APIs, OPA, and Temporal worker. It does **not**
install or operate these required dependencies:

- PostgreSQL
- Redis
- Neo4j
- S3-compatible object storage
- A Temporal server/namespace
- An ingress controller or TLS certificate manager

The chart's production deployment guide assumes these dependencies are provided
separately. On an Always Free single VM, you can either run them as separate
workloads on the same k3s node for a demo, or connect the chart to services you
operate elsewhere. If you put the dependencies in k3s, use persistent volumes,
restrict access to the cluster, and back up the data off the VM. A pod restart
policy or PVC is not a backup.

The repository's `docker/docker-compose.yml` is **development-only**: it runs a
Vite development server and a Temporal development server, among other
development defaults. Do not expose that Compose stack directly to the public
Internet. The production image build file,
`docker/docker-compose.production-build.yml`, only builds images; it does not
start the app or dependencies.

## 1. Plan the instance and domain

1. In the OCI Console, create an Ubuntu ARM/Ampere A1 VM if the shape is
   available in your region and tenancy. A1 capacity is not guaranteed. The
   small x86 Micro shape is generally too constrained for this multi-service
   application and its data stores.
2. Allocate a persistent boot volume and record the VM's public IP.
3. Optionally register a domain or subdomain and create an `A` record pointing
   to the public IP. A domain is needed for a convenient HTTPS setup.
4. In the VCN security list or network security group, allow inbound:
   - TCP 22 from **your IP address only** (SSH)
   - TCP 80 and 443 from the Internet (HTTP/HTTPS)

   Do not add public ingress rules for PostgreSQL (5432), Neo4j (7474/7687),
   Redis (6379), Temporal (7233/8233), S3 (for example 8333), or Kubernetes API
   (6443). Keep those services inside the cluster/private network.

The VM must have enough disk for container images, logs, and database data.
Keep free disk space available for upgrades and database maintenance. OCI Free
Tier limits and capacity can change; check the OCI Console and current OCI
documentation rather than relying on a fixed quota from this guide.

## 2. Install k3s and Helm

Connect to the VM over SSH, update the operating system, then install k3s using
the official k3s installation instructions. For a basic single-node setup, the
standard k3s server installation is sufficient. Install Helm using its official
installation instructions as well.

Verify the cluster and available ingress class:

```bash
sudo kubectl get nodes -o wide
sudo kubectl get ingressclass
```

k3s commonly includes Traefik as its ingress controller. The AskMe chart's
default ingress class is `nginx`; either install and configure an NGINX ingress
controller, or set `ingress.className` to the class actually installed (often
`traefik`). Ensure the controller binds to ports 80 and 443 on the VM and that
the OCI network rules allow those ports.

Use `sudo` with `kubectl`/`helm` if that is how k3s was installed, or configure
your account to use the k3s kubeconfig. Do not expose the Kubernetes API to the
public Internet merely to administer the cluster; use SSH or another restricted
administration path.

## 3. Build and publish ARM64 images

The A1 VM is ARM64. Check that the backend's native Python dependencies and all
third-party images you select support ARM64. Build the application images for
the VM architecture and push them to a registry reachable by the VM, such as
GHCR or OCI Container Registry.

From a checkout of the repository (locally or on the VM), for a registry that
accepts `docker buildx` pushes:

```bash
docker buildx build --platform linux/arm64 \
  -f docker/services/Dockerfile \
  -t REGISTRY/ai-enterprise-assistant-backend:TAG \
  --push .

docker buildx build --platform linux/arm64 \
  -f docker/client/Dockerfile.production \
  -t REGISTRY/ai-enterprise-assistant-frontend:TAG \
  --push .
```

Replace `REGISTRY` and `TAG` with your registry path and an immutable version
or commit identifier. Authenticate to the registry using its documented
method. If the cluster needs credentials to pull private images, create an
image-pull Secret and set `backend.imagePullSecrets` as described in the Helm
chart documentation. Do not put registry credentials in the image or commit
them to Git.

If a build fails for ARM64, resolve and test the dependency/platform issue
before deploying. Do not assume an AMD64 image will run efficiently or at all
on an A1 node.

## 4. Deploy the dependencies first

Provision PostgreSQL, Redis, Neo4j, S3-compatible storage, and Temporal before
installing the application chart. The app pods must be able to resolve and
connect to each configured endpoint.

For a single-node demo, dependencies can run in the same k3s cluster using
separately maintained Helm charts or Kubernetes manifests. Configure durable
PVCs and authentication, and make sure only the required in-cluster clients can
reach each service. Keep the stateful services out of the public ingress. A
local-path volume uses the VM's disk and does not protect data if the VM or disk
is lost.

Use a real, persistent Temporal deployment for durable workflow execution. The
Temporal `server start-dev` process in the development Compose file is not a
production Temporal cluster. Similarly, SeaweedFS in Compose is a development
example; validate S3-compatible uploads, downloads, and deletions against the
object store you choose.

The Helm chart does not include manifests for these infrastructure services.
Follow the chosen dependency providers' deployment and backup instructions,
then note the in-cluster DNS names, ports, database names, users, and credentials
for the values and Kubernetes Secret in the next step.

## 5. Prepare private Helm values and secrets

Create a private values file outside the repository, for example
`/etc/askme/values.yaml`. Start with the chart defaults and update at least:

- Backend and frontend image repositories and immutable tags/digests.
- `backend.env` connection settings for PostgreSQL, Redis, Neo4j, S3-compatible
  storage, and Temporal.
- `temporal.address` and `temporal.namespace`.
- `ingress.enabled`, the installed ingress class, the real hostname, and TLS
  settings.
- `realtime.allowedOrigins` to the exact public HTTPS origin of the frontend.
- Replica counts and resource settings for a single node.
- `services.evaluation.enabled: false` unless evaluation is needed.
- `codeAgent.enabled: false` unless a separately secured Docker executor has
  been configured and reviewed.

For a single VM, reduce the chart's default replica counts to one for each
enabled workload. The defaults target a larger cluster and may exhaust a small
instance. Start with conservative requests and limits and monitor memory, CPU,
and disk. Document conversion, ingestion, and embedding can require substantially
more memory/CPU than idle API traffic; test with representative documents.

Example settings to adapt (this is **not** a complete values file):

```yaml
backend:
  image:
    repository: REGISTRY/ai-enterprise-assistant-backend
    tag: "COMMIT_OR_RELEASE"
  env:
    APP_ENV: production
    TEMPORAL_ENABLED: "true"
    POSTGRES_HOST: postgres.YOUR_NAMESPACE.svc.cluster.local
    POSTGRES_PORT: "5432"
    POSTGRES_DB: askme
    POSTGRES_USER: askme
    REDIS_HOST: redis.YOUR_NAMESPACE.svc.cluster.local
    REDIS_PORT: "6379"
    NEO4J_URL: bolt://neo4j.YOUR_NAMESPACE.svc.cluster.local:7687
    NEO4J_USERNAME: neo4j
    S3_URL: http://s3.YOUR_NAMESPACE.svc.cluster.local:8333
  # Set small, tested requests/limits suitable for the chosen VM.

frontend:
  image:
    repository: REGISTRY/ai-enterprise-assistant-frontend
    tag: "COMMIT_OR_RELEASE"

realtime:
  allowedOrigins: "https://askme.example.com"

ingress:
  enabled: true
  className: traefik # Use the IngressClass installed in your cluster.
  hosts:
    - host: askme.example.com
      paths:
        - path: /
          pathType: Prefix
```

Use the exact service names/ports from the dependency installation. The example
does not show passwords or every chart option. Follow
[`deploy/helm/ai-enterprise-assistant/README.md`](../deploy/helm/ai-enterprise-assistant/README.md)
for the complete backend environment and secret requirements. In particular,
the Kubernetes Secret must contain the keys listed under `secretKeys` for every
enabled service. Generate unique, high-entropy credentials for `JWT_SECRET`,
`SECRET`, database passwords, and `TEMPORAL_ACTIVITY_JWT_SECRET`; never reuse
the development defaults.

Create the Secret from a private env file readable only by the administrator.
Do not put it in source control, Helm values, image layers, or command history.
For example:

```bash
sudo kubectl create namespace askme
sudo kubectl --namespace askme create secret generic \
  ai-enterprise-assistant-secrets \
  --from-env-file=/etc/askme/private-secrets.env
```

Set `backend.existingSecret` to this Secret name in the private values file.
Use a secret manager integration where available. Kubernetes Secret values are
base64-encoded, not automatically encrypted; restrict RBAC and enable encryption
at rest if supported by the cluster setup.

### Production mode

The chart's `productionMode: true` validation requires immutable image digests,
an enabled NetworkPolicy, and explicit egress destinations. Configure and
validate those restrictions for the chosen CNI and dependency network before
turning production mode on. The chart's NetworkPolicy is not a substitute for
OCI VCN rules or host firewall rules. If this is a public production service,
follow the stricter workflow in
[`production_deployment.md`](production_deployment.md), including backups,
network policy, image digests, and security review. A single free VM is still
not highly available or a managed production platform.

## 6. Validate and install the chart

Run these commands from the repository root on a machine configured to access
the k3s cluster:

```bash
helm lint deploy/helm/ai-enterprise-assistant \
  --values /etc/askme/values.yaml

helm template askme deploy/helm/ai-enterprise-assistant \
  --namespace askme \
  --values /etc/askme/values.yaml

helm upgrade --install askme deploy/helm/ai-enterprise-assistant \
  --namespace askme --create-namespace \
  --values /etc/askme/values.yaml

kubectl --namespace askme get pods,services,ingress
kubectl --namespace askme get events --sort-by=.lastTimestamp
```

The chart runs a database migration Job before the application rollout. Back up
the database before the first migration and before future upgrades. Do not use a
schema downgrade as a replacement for restoring a backup. Check pod logs and
readiness before opening the application to users.

If the site is not reachable, verify the DNS record, OCI security rules, VM
firewall, ingress controller, IngressClass, ingress status, and TLS setup. Verify
that the browser-facing origin exactly matches `realtime.allowedOrigins`.

## 7. Operations and limitations

- **Backups:** regularly back up PostgreSQL, Neo4j, and object storage to a
  separate location and test restoration. A backup on the same VM is not
  sufficient.
- **Updates:** pin image versions; build and test new images before changing
  values. Back up state before chart upgrades and migrations.
- **Monitoring:** monitor memory pressure, CPU, free disk, pod restarts, and
  database health. A node restart or resource shortage affects the entire app.
- **Security:** keep database and internal service ports private, use HTTPS,
  rotate secrets, restrict SSH, and disable unused integrations/features.
- **Availability:** one VM and one local disk provide no failover. OCI can
  reclaim resources under its applicable Always Free terms; keep independent
  backups and a redeployment plan.
- **Code execution:** leave the CodeAgent disabled unless its dedicated executor,
  isolation, network egress, and authentication have been separately configured
  and security-reviewed. Do not mount the k3s node's unrestricted Docker socket
  into an application pod.

For a managed Kubernetes deployment and additional production controls, see
[`production_deployment.md`](production_deployment.md) and the
[Helm chart guide](../deploy/helm/ai-enterprise-assistant/README.md).
