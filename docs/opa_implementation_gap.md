# OPA Implementation Gap

Status: **open**. This document records how Open Policy Agent (OPA) is wired into
the project today, what is missing, and what is needed to close the gap.

Related files:

- `server/config/opa/rbac.rego`: the Rego policy (package `askme.rbac`)
- `server/src/features/authentication/opa.py`: `OPARBACEnforcer`, `default_opa_enforcer`, `require_opa_permission`
- `server/tests/test_opa_rbac.py`: unit tests (all run with `opa_url=""`, i.e. local evaluation only)
- `docker/docker-compose.yml`, `deploy/helm/ai-enterprise-assistant/`: deployment definitions

## 1. How OPA is meant to work

Authorization decisions are centralized behind a single call:

```python
decision = await default_opa_enforcer.check_permission(user, action, resource)
if not decision.allowed:
    raise HTTPException(status_code=403, detail=decision.reason)
```

`check_permission` builds `{"input": {"user": {id, email, groups, permissions}, "action": ..., "resource": ...}}`
and evaluates it in this order:

1. `OPA_ENABLED=false`: allow everything (`evaluated_by="bypass"`).
2. `OPA_URL` set: POST the input to the OPA server and read `result` (a bare boolean or `{"allow": ...}`).
   - On error with `OPA_FAIL_CLOSED=true` (default): deny (`evaluated_by="opa_error"`).
   - On error with `OPA_FAIL_CLOSED=false`: fall through to step 3.
3. `OPA_URL` empty: `OPARBACEnforcer.evaluate_local()`, a hand-written Python re-implementation of the Rego rules.

The policy in `rbac.rego` is deny-by-default and covers these actions:

| Action | Granted when |
|---|---|
| any | user in `admin` group |
| `chat:invoke`, `chat:read`, `chat:write`, `chat:delete` | non-empty `user.email` |
| `tool:web_search` | group `web-search-enabled` or `demo-full-access` |
| `tool:doc_search` | group `document-search-enabled` or `demo-full-access` |
| `document:upload_common` / `document:upload_private` | matching flag in `user.permissions` is true |
| `document:read`, `document:delete` | user group intersects `resource.visibility_groups` |
| `hitl:approve`, `hitl:reject` | group `admin`, `hitl_approvers` or `approvers`, or `resource.requested_by == user.email` |

## 2. The gap

### 2.1 No OPA server is deployed

- `docker/docker-compose.yml` has no OPA service, and `OPA_URL` is not set for any backend service.
- The Helm chart (`deploy/helm/ai-enterprise-assistant/templates/`) has no OPA deployment, sidecar or ConfigMap for the policy.
- `rbac.rego` is not mounted or loaded anywhere.

**Consequence:** in the default Docker and Helm setups `OPA_URL` is empty, so every
`check_permission` call goes to `evaluate_local()`. The Rego file is never evaluated.
The Python re-implementation is what actually enforces access. The "OPA" label is
currently misleading.

### 2.2 Two implementations that can drift

`rbac.rego` and `evaluate_local()` (plus the `TOOL_ACCESS_GROUPS` constant) encode
the same rules twice, with no test tying them together. Known divergence:

| Case | Rego | `evaluate_local` |
|---|---|---|
| `document:read` / `document:delete` on a resource with **no** `visibility_groups` | **denied** (requires a group intersection) | **allowed** if the user has an email |

Other differences to be aware of:

- Rego allows `hitl:approve` / `hitl:reject` when `requested_by == email` with no extra guard. The Python version also requires `email` to be non-empty.
- Group names for approvers (`admin`, `hitl_approvers`, `approvers`) and tool groups are duplicated as literals in both places.

### 2.3 Only part of the policy is enforced at call sites

Calls to `default_opa_enforcer` found so far (the search was not exhaustive across the whole repo):

| Location | Action(s) checked |
|---|---|
| `rag/chat/api/routes/chats.py` (`_build_chat_generator`) | `tool:doc_search`, `tool:web_search` (results become `doc_search_allowed` / `web_search_allowed`) |
| `rag/chat/api/routes/hitl.py` | `chat:read`, `hitl:approve`, `hitl:reject` |

Not routed through OPA:

- `rag/knowledge/api/routes/documents.py` uses `require_upload_permission()`, which reads `user.permissions` directly (bucket `users` means `upload_private`, anything else means `upload_common`). Policy actions `document:upload_common`, `document:upload_private`, `document:read` and `document:delete` are therefore **defined but not enforced via OPA**.
- Document listing is filtered by `visibility_groups=user.groups` inside the Neo4j query, not by policy.
- The chat CRUD routes (create, list, get, save, delete) rely on `require_user` and per-user queries, not on `chat:read/write/delete` checks.
- `require_opa_permission(action)` (the FastAPI dependency factory) appears to be unused.

### 2.4 Failure-mode behavior

- `OPA_ENABLED=false` bypasses all checks silently.
- `OPA_FAIL_CLOSED=false` turns an OPA outage into a silent fallback to local rules instead of a denial.
- The remote-OPA denial reason is generic (`"Denied by OPA policy."`), unlike the specific local reasons.

### 2.5 Tests only cover the local path

`test_opa_rbac.py` constructs `OPARBACEnforcer(opa_url="")` for every positive test.
The only remote-path test checks fail-closed against an unreachable URL. Nothing
verifies that the Rego policy produces the same decisions as `evaluate_local()`.

## 3. Proposed work

1. **Deploy OPA.**
   - Add an `opa` service to `docker/docker-compose.yml` (`openpolicyagent/opa`, `run --server`, with `server/config/opa` mounted read-only).
   - Set `OPA_URL=http://opa:8181/v1/data/askme/rbac/allow` and `OPA_ENABLED=true` on the services that call the enforcer (`chat-service`, `rag-service`, `server`).
   - Add the equivalent Deployment/Service and a ConfigMap for the policy to the Helm chart, plus `values.yaml` entries.
2. **Make the policy the single source of truth.**
   - Either remove `evaluate_local()` (fail closed when OPA is unreachable), or keep it strictly as a dev fallback and align it with the Rego.
   - Resolve the `visibility_groups` divergence and decide which behavior is intended.
3. **Enforce the remaining actions through OPA.**
   - Replace `require_upload_permission()` with `document:upload_*` checks, and add `document:read` / `document:delete` checks with the resource's `visibility_groups`.
   - Use `require_opa_permission()` on the chat CRUD routes.
4. **Add tests.**
   - Rego unit tests (`opa test`) next to the policy.
   - A parity test that runs the same input matrix through the Rego (via `opa eval` or a test container) and `evaluate_local()`, if the local fallback is kept.
   - Integration tests against a running OPA container.
5. **Harden failure modes.**
   - Log a startup warning when OPA is enabled but `OPA_URL` is empty (so it is obvious the Rego is not in use).
   - Consider failing startup in production profiles unless `OPA_URL` is set.
   - Return `result.reason`-style messages from the policy if useful for 403 details.
6. **Update the docs.** `docs/security_privacy_guardrails.md` should describe the actual enforcement path once the above is done.

## 4. Quick verification checklist

- [ ] `docker compose ps` shows an `opa` container.
- [ ] `curl -X POST $OPA_URL -d '{"input": {...}}'` returns `{"result": true|false}`.
- [ ] A user without `web-search-enabled` is denied `tool:web_search` by the remote OPA (check the decision's `evaluated_by == "opa"`).
- [ ] Stopping the OPA container results in 403s (fail-closed), not silent allows.
- [ ] Document upload/read/delete decisions appear in OPA decision logs.
