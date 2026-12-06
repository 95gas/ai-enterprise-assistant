# OPA Implementation Status

Status: **Docker Compose, local development, and Helm use the Rego policy through
an OPA container.** The Python enforcer has no local policy simulation or allow-all
switch; missing configuration, transport errors, and malformed OPA responses deny
the request.

## Active enforcement path

- Docker Compose runs `openpolicyagent/opa:1.4.2`, mounts
  `config/opa` read-only (OPA watches the directory for policy updates),
  and configures backend services to call
  `http://opa:8181/v1/data/askme/rbac/allow`.
- `start-dev.ps1` starts the selected application services through Compose;
  Compose injects `http://opa:8181/v1/data/askme/rbac/allow` into backend
  containers. For a directly launched process, set `OPA_URL` to the host-local
  endpoint `http://127.0.0.1:8181/v1/data/askme/rbac/allow`.
- Helm installs an OPA Deployment, ClusterIP Service, and policy ConfigMap. CI
  checks the chart copy at `deploy/helm/ai-enterprise-assistant/files/rbac.rego`
  against the Compose policy, and backend pods receive the in-cluster `OPA_URL`
  automatically.
- Knowledge-service uploads call `document:upload_common` or
  `document:upload_private` according to the target bucket. Document reads and
  deletes load the document's visibility groups/uploader from Neo4j and ask OPA
  with `document:read` or `document:delete`. Missing document metadata is denied.
  Listing remains additionally filtered in the Neo4j query by user groups.
- The canonical policy is `config/opa/rbac.rego`; focused Rego tests live in
  `config/opa/rbac_test.rego` and run with `opa test config/opa -v`. CI also
  checks that the packaged Helm policy copy matches the canonical file.

## Remaining enforcement boundary

Chat CRUD remains scoped by user-specific database queries rather than separate
`chat:read`, `chat:write`, and `chat:delete` OPA calls. Those policy actions are
defined, but the per-user query boundary is the enforcement used by those routes.
Document visibility is also enforced as a retrieval-layer filter in addition to
the OPA checks on individual document reads/deletes.

The Compose OPA API is published on host loopback only for local development;
Compose backends use the internal service address. The Helm OPA Service is
cluster-internal. If OPA becomes unavailable, authorization requests fail closed.

## Policy actions

`config/opa/rbac.rego` is deny-by-default and currently defines:

| Action | Grant condition |
|---|---|
| Enumerated policy actions | User belongs to `admin`; unknown action names are denied |
| `chat:invoke`, `chat:read`, `chat:write`, `chat:delete` | Non-empty user email |
| `tool:web_search` | `web-search-enabled` or `demo-full-access` group |
| `tool:doc_search` | `document-search-enabled` or `demo-full-access` group |
| `tool:filesystem` | `filesystem-access-enabled` group; `admin` also grants enumerated actions |
| `document:upload_common` / `document:upload_private` | Matching permission is true |
| `document:read` / `document:delete` | User group matches document visibility or user is the uploader |
| `hitl:approve` / `hitl:reject` | Approver group and requester differs from actor |

The application sends `{ "input": { "user": ..., "action": ..., "resource": ... } }`
to OPA and expects the Data API response's `result` to be a boolean (or an object
with a boolean `allow` field).
