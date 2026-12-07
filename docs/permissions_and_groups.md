# Permissions, groups, and tool access

This guide explains how to provision users and control the capabilities enforced
by the application. The main policy is `config/opa/rbac.rego`; OPA is deny-by-
default and backend services make authorization decisions. A browser setting or
chat prompt cannot grant a user a policy group.

For the current enforcement path and known boundaries, see
[OPA implementation status](opa_implementation_gap.md). For local-file access,
see [Local filesystem access](local_filesystem.md); for connected Google
accounts, see [Google Workspace integration](google_workspace_integration.md).

## The different controls

These controls are related, but they are not interchangeable:

| Control | What it governs | How it is assigned |
| --- | --- | --- |
| User groups | Search tools, filesystem tool access, document visibility, administrator and approval rules | `scripts/create_user.py` or `config/users.yaml` |
| Upload permissions | Uploading to the common or private document collection | `--upload-common` / `--upload-private`, or configured permission rules |
| Document visibility | Which indexed documents a user may list, retrieve, read, or delete | Document visibility groups and uploader identity; enforced in OPA and retrieval filters |
| Local filesystem access | Whether the user can invoke filesystem tools | Group `filesystem-access-enabled` (or `admin`) |
| Local filesystem grants | Which files/folders an authorized, connected local agent can expose; writes have a separate approval gate | Per-user grants in Settings and local-agent configuration |
| Google Workspace | Whether a user's connected Google account is available to a chat and whether a particular operation needs approval | Deployment enablement, user opt-in, account connection, per-chat toggle, and inline approval |

Grant only the capabilities a user needs. In particular, `admin` is not a
convenient alias for ordinary search access: it bypasses every action currently
defined in the OPA policy.

## OPA actions and policy groups

The canonical policy is `config/opa/rbac.rego`. Policy checks use the
authenticated user's identity, groups, and permissions, together with the
requested action and (for documents or approvals) resource metadata.

| Action or capability | Current grant condition |
| --- | --- |
| Chat invoke/read/write/delete | Authenticated user has a non-empty email. Chat records are additionally scoped to the user's own account in the database. |
| Web search (`tool:web_search`) | Group `web-search-enabled` or `demo-full-access` |
| Document search (`tool:doc_search`) | Group `document-search-enabled` or `demo-full-access` |
| Local filesystem tools (`tool:filesystem`) | Group `filesystem-access-enabled` |
| Upload to common collection (`document:upload_common`) | `permissions.upload_common` is `true` |
| Upload to private collection (`document:upload_private`) | `permissions.upload_private` is `true` |
| Read/delete an individual document | User is in one of the document's `visibility_groups`, or is its uploader |
| HITL approve/reject | Requesters may decide their own requests; `admin`, `hitl_approvers`, or `approvers` may decide requests from other users |
| Defined policy actions | Group `admin`; unknown action names are denied |

Group names are exact strings. The `demo-full-access` group is a shortcut for
**both search tools only**; it does not grant document uploads or the
administrator override. An authenticated requester may decide their own
pending action; `admin`, `hitl_approvers`, and `approvers` may decide requests
from other users. Unknown actions remain denied. Admin authorization decisions are
written to the structured audit logger. Review policy changes carefully before
assigning that group.

The policy contains chat CRUD actions, but those routes currently enforce
per-user database scoping rather than making a separate OPA call for every chat
operation. Document listing and search also rely on group-based database/retrieval
filters in addition to OPA checks for individual document operations. See the
[OPA status guide](opa_implementation_gap.md) before treating those boundaries as
independent authorization layers.

## Create users with different capabilities

The root [development quick start](../README.md#development-with-docker-compose) shows the
initial user-creation command. To create additional accounts, run the same
script from the root; it prompts for a password and creates or updates the
PostgreSQL-backed account:

```powershell
docker compose --file docker/docker-compose.yml `
  --env-file config/secrets.env exec auth-service `
  python -m scripts.create_user `
    --email analyst@example.com `
    --name "Analyst" `
    --groups web-search-enabled `
    --upload-common
```

`--groups` accepts a comma-separated list. Quote a list containing commas in
PowerShell. Upload flags are independent of groups and are false unless
specified on the command. Example starting profiles:

| Profile | Example arguments | Result |
| --- | --- | --- |
| Basic chat user | No `--groups` or upload flags | Chat access; no search or filesystem tools and no uploads |
| Web researcher | `--groups web-search-enabled` | Web search |
| Knowledge-base reader | `--groups document-search-enabled` | Document search (subject to document visibility filters) |
| Local filesystem user | `--groups filesystem-access-enabled` | Filesystem tools, subject to local-agent connection and saved path grants |
| Research user | `--groups "web-search-enabled,document-search-enabled"` | Both search tools |
| Common uploader | `--upload-common` | Uploads to common collection; no search access unless separately granted |
| Private uploader | `--upload-private` | Uploads to private collection; no search access unless separately granted |
| Full search demo | `--groups demo-full-access` | Both search tools; no upload/admin grant by this group alone |
| Policy administrator | `--groups admin` | Broad OPA override; reserve for trusted administrators |

For example, create a user who can use the filesystem tool (after their local
agent and path grants are configured):

```powershell
docker compose --file docker/docker-compose.yml `
  --env-file config/secrets.env exec auth-service `
  python -m scripts.create_user `
    --email files.user@example.com `
    --name "Files User" `
    --groups filesystem-access-enabled
```

When updating an existing account with `create_user.py`, include its full
intended group list because the command replaces the stored groups. Alternatively,
add the group under that user's `credentials.groups` mapping in `config/users.yaml`
and have the user sign in again to apply the mapping.

For example, give a user both search tools and common-collection upload access:

```powershell
docker compose --file docker/docker-compose.yml `
  --env-file config/secrets.env exec auth-service `
  python -m scripts.create_user `
    --email researcher@example.com `
    --name "Researcher" `
    --groups "web-search-enabled,document-search-enabled" `
    --upload-common
```

To grant approval capabilities without making someone an administrator, use
`hitl_approvers` (or the policy's `approvers` alias) rather than `admin`.
Any authenticated requester may approve or reject their own request. Users in
`admin`, `hitl_approvers`, or `approvers` may also review requests from others.
Decisions are one-time atomic transitions with structured audit records.
In the chat approval card, **Allow once** approves only the reviewed action;
**Allow for this chat** also skips future prompts for that same tool in that
chat, scoped to the current user.

### Provisioning behavior

- User groups and upload flags supplied to `create_user.py` are stored with the
  account. Use lower-case email addresses consistently.
- During successful authentication, the auth service adds the user's email as
  a group if it is not already present, then applies any email-specific mapping
  under `credentials.groups` in `config/users.yaml` and saves the user.
- Group assignments from `config/users.yaml` therefore take effect at login;
  have the user sign out and back in after changing a mapping. `extend` adds
  configured groups without removing existing ones. `substitute` replaces the
  existing group list with the configured groups, then adds the user's email.
- `create_user.py` saves the flags provided in that invocation. When using it to
  update an account, include the complete intended group list and all intended
  upload flags; omitted upload flags are false in the newly constructed user.
- Groups such as `web-search-enabled` are policy entitlements, not document
  access grants by themselves. A document-search user only sees documents
  allowed by the document's visibility metadata and the retrieval filters.

## Configure group mappings in `config/users.yaml`

Use this file when an entitlement should be managed centrally by account email,
rather than passed manually to each `create_user.py` invocation. Replace the
example entries in the repository's `config/users.yaml` with the accounts and
group names used by your deployment. Example:

```yaml
credentials:
  groups:
    analyst@example.com:
      mode: extend
      groups:
        - web-search-enabled
        - document-search-enabled
        - filesystem-access-enabled
    approver@example.com:
      mode: extend
      groups:
        - hitl_approvers
    restricted@example.com:
      mode: substitute
      groups:
        - document-search-enabled
```

`extend` preserves the account's existing groups and appends the configured
ones. `substitute` replaces the account's existing groups with the configured
list; authentication then ensures the user's own email is also present. A
substitute mapping is useful for centrally managed entitlements, but can remove
groups that were assigned by the user-creation script. A mapping with an empty
`groups` list currently makes no change, so do not use it as a way to clear
memberships.

Treat this file as authorization configuration: keep it reviewed, deploy the
same intended policy/configuration to all relevant services, and do not add
untrusted user-controlled group names. `config/users.yaml` is loaded by the
shared settings loader; a Compose service restart may be needed after editing
configuration that is already loaded into a running process.

## Development personas and document visibility

The development Compose stack mounts `config/users.development.yaml` into the
auth service. It is intentionally separate from `config/users.yaml`, so these
test entitlements are not included in production configuration. Create or reset
the local accounts with:

```powershell
docker compose --file docker/docker-compose.yml `
  --env-file config/secrets.env exec auth-service `
  python -m scripts.create_demo_users
```

The script prompts for a shared local password and confirmation. It is
development-only and requires `APP_ENV=development`, which the development
Compose stack sets.

| Account | Tool access | Visibility groups | Upload permission |
| --- | --- | --- | --- |
| `sales.reader@example.com` | Document search | `demo-sales` | None |
| `sales.uploader@example.com` | Document search | `demo-sales` | Common collection |
| `hr.reader@example.com` | Document search | `demo-hr` | None |
| `cross-team.reader@example.com` | Document search | `demo-sales`, `demo-hr` | None |
| `private.uploader@example.com` | Document search | `demo-private` | Private collection |
| `web.researcher@example.com` | Web search only | None | None |
| `local.admin@example.com` | Development admin, web and document search | `demo-sales`, `demo-hr`, `demo-private` | Common and private collections |

`local.admin@example.com` is for local development only. It receives the `admin`
group plus the demo visibility and upload groups, so it can exercise all
currently defined OPA actions and see documents assigned to the listed demo
groups. The `admin` group satisfies the filesystem policy entitlement, but does
not configure a local agent or grant any paths; Google Workspace still requires
its separate setup. Never provision this account in production.

To test document isolation, sign in as `sales.uploader@example.com` and upload a
document to the common collection with visibility group `demo-sales`. The sales
reader and cross-team reader should be able to find it; the HR reader should
not. Upload another document with visibility group `demo-hr` to test the reverse
boundary. A document intended for both teams should have both groups set. For
private uploads, use `private.uploader@example.com` and set `demo-private` as
the document visibility group.

The collection (common/private) controls where an upload is stored and requires
the corresponding upload permission. `visibility_groups` control who can
discover and access the document; they are separate settings. Use the exact
group names shown above in the upload form. After changing the development
mapping file, restart `auth-service` and sign in again for the updated groups to
take effect.

## Configure upload permissions by group

For centrally managed upload access, `credentials.permissions` can set the
user permission fields (`upload_common`, `upload_private`, and `app_name`) based
on included/excluded emails or groups. The current OPA policy uses
`upload_common` and `upload_private` for document upload authorization;
`app_name` is not an OPA upload grant. Exclusions take precedence. For example:

```yaml
credentials:
  permissions:
    upload_common:
      include:
        - common-uploaders
      exclude:
        - upload-suspended
    upload_private:
      include:
        - private-uploaders
      exclude: []
```

Assign users to those groups in `credentials.groups` or `create_user.py`. When a
feature is configured under `credentials.permissions`, its value is recalculated
during authentication from the include/exclude rules; it can override a flag
that was saved on the user by `create_user.py`. If no rule is configured for a
feature, its account value is left unchanged. Choose a single authoritative
workflow for each permission to avoid surprising overrides.

Permission evaluation is: start denied; an exact user email or any user group
in `include` enables the feature; an exact email or group in `exclude` disables
it again. Keep configured email values consistent with the lowercase email used
by user accounts.

## Other tool families

### Local filesystem

Filesystem tool access is granted by `filesystem-access-enabled` (or `admin`);
`web-search-enabled`, `document-search-enabled`, and `demo-full-access` do not
grant it. The user also needs a connected per-user filesystem agent and explicit
file/folder grants in Settings, within the mounted host root. Write, edit, and
directory-creation operations require chat approval, and the agent independently
checks the mount and grant. Follow the [local filesystem guide](local_filesystem.md)
for server tokens, mounting, grant paths, and troubleshooting.

### Google Workspace

Workspace availability is also independent of OPA search groups. It requires
deployment enablement, the user's Settings opt-in, a connected Google account,
and the per-chat switch. Gmail body/attachment reads and mutations are subject to
inline approval policy. See [Google Workspace integration](google_workspace_integration.md)
for OAuth scopes, data isolation, and approval details.

## Verify and troubleshoot access

1. Inspect the account's saved groups and permissions in the user record through
   the deployment's approved administrative/database workflow. Do not expose
   password hashes or tokens in logs or tickets.
2. Confirm the groups match the exact strings in `config/opa/rbac.rego`, and
   check for an email-specific `extend` or `substitute` rule in `config/users.yaml`.
3. Have the user sign out and back in after changing account groups or central
   mappings so authentication reloads and persists the current membership.
4. Confirm OPA is reachable and using the intended policy. Authorization fails
   closed when OPA is unavailable or returns an invalid response; see the
   [OPA status guide](opa_implementation_gap.md).
5. For document search, verify both the user's search entitlement and the
   document's visibility groups/uploader metadata. Search entitlement does not
   make every document visible.
6. For uploads, verify the correct `upload_common` or `upload_private` value and
   the target collection. A search group alone does not grant upload permission.

Avoid troubleshooting by assigning `admin`: doing so can mask a missing
entitlement and grants a wider set of capabilities than the feature being
diagnosed.
