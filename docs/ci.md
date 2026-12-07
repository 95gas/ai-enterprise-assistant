# Continuous integration

The GitHub Actions workflow in [`.github/workflows/ci.yml`](../.github/workflows/ci.yml)
validates pull requests and pushes to `main`. The workflow file is the source of
truth for exact commands, tool versions, and the files covered by each check.

## When it runs

- Every `pull_request` event.
- Every push to the `main` branch.

The workflow uses read-only repository permissions for validation. The image job
adds package-write and OIDC permissions because it publishes and signs images on
pushes to `main`.

## Jobs

Four jobs run independently on Ubuntu runners:

| Job | What it checks |
| --- | --- |
| `python` | Installs the chat-service development dependencies with `uv`, runs Ruff on an explicitly selected set of Python paths, and runs the chat-service, realtime-service, and shared-security pytest suites. Before the chat tests, it assembles a temporary import layout from shared code and the related services. |
| `frontend` | Installs the client dependencies from `client/yarn.lock`, then runs `yarn lint` and `yarn build` in `client/`. |
| `policy-and-chart` | Runs the OPA policy tests, verifies the Helm-packaged RBAC policy matches the canonical policy, lints and renders the Helm chart, and checks deployment assumptions, including that production mode rejects development defaults. |
| `security-scan` | Runs Gitleaks and Trivy against the repository filesystem. Trivy checks for secrets and vulnerabilities at `CRITICAL` and `HIGH` severity; `config/secrets.env` is excluded. A Trivy finding at those severities fails the job. |

The Python Ruff invocation is intentionally scoped to the paths listed in the
workflow; it is not a Ruff check of every Python file in the repository. The
pytest commands likewise run the three named test suites, not every test suite
in the repository.

## Container build, scan, and publication

The `build-and-publish-images` job starts only after all four validation jobs
pass. It builds the backend and frontend images using
`docker/services/Dockerfile` and `docker/client/Dockerfile.production`, tags
them with the commit SHA, and scans both for `CRITICAL` and `HIGH` vulnerabilities.
It also pulls `openpolicyagent/opa:1.4.2`, scans that image, and generates SBOMs
for the backend, frontend, and OPA images.

On pull requests, this job still builds and scans the images and generates the
SBOMs, but it does **not** push or sign the images. On a push to `main`, it logs
in to GHCR, pushes the backend and frontend images tagged with the commit SHA,
and signs those two published images with keyless Cosign. The OPA image is scanned
and included in SBOM generation, but this workflow does not publish or sign it.

In short, a failed validation or image scan blocks the image job. Successful
pull requests validate the candidate without publishing images; successful
pushes to `main` also publish and sign the backend and frontend images.

## Deploying published images to local Kubernetes

This is useful for checking the exact CI-built artifacts in Kubernetes, for
example with Docker Desktop Kubernetes or another local cluster. It is not a
replacement for the regular development stack: the Helm chart expects its
database, cache, object storage, and Temporal dependencies to be available
outside the chart. See the [Helm deployment guide](../deploy/helm/ai-enterprise-assistant/README.md)
for those requirements and the full configuration.

CI publishes images only after a successful push to `main`, using the commit
SHA as the tag (there is no `latest` tag):

```text
ghcr.io/<owner>/<repository>-backend:<commit-sha>
ghcr.io/<owner>/<repository>-frontend:<commit-sha>
```

Use the full commit SHA shown on the successful `main` workflow run. The chart's
default repositories are `ghcr.io/95gas/ai-enterprise-assistant-backend` and
`ghcr.io/95gas/ai-enterprise-assistant-frontend`; if deploying images from a
fork or another repository, override those repositories too. The chart defaults
to tag `0.1.0`, so override the tags to select the CI-built images.

For a non-production local install, create a values file such as
`local-images.yaml`:

```yaml
productionMode: false
backend:
  image:
    repository: ghcr.io/95gas/ai-enterprise-assistant-backend
    tag: "<full-commit-sha>"
frontend:
  image:
    repository: ghcr.io/95gas/ai-enterprise-assistant-frontend
    tag: "<full-commit-sha>"
```

Then install or upgrade the chart in the active Kubernetes context:

```sh
helm upgrade --install askme deploy/helm/ai-enterprise-assistant \
  --namespace askme --create-namespace \
  --values path/to/local-values.yaml \
  --values local-images.yaml
```

The deployment still needs a Kubernetes Secret and valid settings for the
external services described in the Helm guide. `productionMode: false` avoids
the chart's production-only digest and hardening validations; it does not make
development placeholder credentials or missing dependencies production-safe.

If the GHCR packages are private, Kubernetes must be able to authenticate to
GHCR when it pulls the images. A `docker login` on the workstation is not a
portable substitute for cluster credentials. The chart currently supports
`backend.imagePullSecrets` for backend and migration pods, but does not wire an
image-pull secret into the frontend pod. For private frontend images, make the
package accessible to the cluster or extend/configure the chart's frontend
service account to use the pull secret before installing.

The chart uses the public `openpolicyagent/opa:1.4.2` image for OPA; CI scans and
generates an SBOM for that image but does not publish it to GHCR. For a
production-mode install, the chart requires SHA-256 digests for backend,
frontend, and OPA images. Use the digest form documented in the Helm guide;
the local example above is for non-production validation.

## Recommended development workflow

For day-to-day feature development, use the Docker Compose development stack
rather than repeatedly deploying published GHCR images. Compose builds the
application from the working tree and starts the development infrastructure,
so code changes are reflected without waiting for a push to `main` and a CI
image publish. From the repository root, the documented command is:

```sh
docker compose --file docker/docker-compose.yml \
  --env-file config/secrets.env up -d --build
```

Set up `config/secrets.env` as described in the root [README](../README.md)
before starting the stack. Use the GHCR + Helm flow when you specifically want
to verify the published image, test Kubernetes configuration or rollout
behavior, or reproduce a deployment using the same commit-SHA-tagged artifacts.
Use image digests where registry-level immutability is required. This is a
useful deployment/integration check, but usually a slower inner development
loop.

## Running checks locally

The commands below correspond to the principal checks in CI; CI remains
authoritative because it also uses pinned action/tool versions and an explicit
Ruff path list.

- Python: install with `uv sync --project services/chat-service --locked --group dev`, then run the workflow's Ruff command and pytest commands from `.github/workflows/ci.yml`.
- Frontend: from `client/`, run `corepack enable`, `yarn install --frozen-lockfile`, `yarn lint`, and `yarn build`.
- Policy and chart: install OPA 1.4.2 and Helm 3.17.3, then run the commands in the `policy-and-chart` job.
- Filesystem and container security scans: run Gitleaks and Trivy with the same configuration shown in the workflow.
