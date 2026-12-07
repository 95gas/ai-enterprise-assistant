package askme.rbac

import rego.v1

default allow := false

# Admins bypass normal checks, except HITL decisions which require an explicit
# approval-group rule below.
allow if {
    "admin" in input.user.groups
    input.action in {
        "chat:invoke",
        "chat:read",
        "chat:write",
        "chat:delete",
        "tool:web_search",
        "tool:doc_search",
        "tool:filesystem",
        "document:upload_common",
        "document:upload_private",
        "document:read",
        "document:delete",
    }
    input.action != "hitl:approve"
    input.action != "hitl:reject"
}

# Chat actions
allow if {
    input.action in {"chat:invoke", "chat:read", "chat:write", "chat:delete"}
    input.user.email != ""
}

# Tool access is granted by policy groups, not by client-supplied flags.
allow if {
    input.action == "tool:web_search"
    some group in input.user.groups
    group in {"web-search-enabled", "demo-full-access"}
}

allow if {
    input.action == "tool:doc_search"
    some group in input.user.groups
    group in {"document-search-enabled", "demo-full-access"}
}

allow if {
    input.action == "tool:filesystem"
    "filesystem-access-enabled" in input.user.groups
}

# Document upload actions
allow if {
    input.action == "document:upload_common"
    input.user.permissions.upload_common == true
}

allow if {
    input.action == "document:upload_private"
    input.user.permissions.upload_private == true
}

# Document read/delete actions with visibility_groups intersection
allow if {
    input.action in {"document:read", "document:delete"}
    some group in input.user.groups
    group in input.resource.visibility_groups
}

allow if {
    input.action in {"document:read", "document:delete"}
    input.user.email != ""
    input.resource.uploaded_by == input.user.email
}

# HITL approval actions
allow if {
    input.action in {"hitl:approve", "hitl:reject"}
    input.user.email != ""
    input.user.email == input.resource.requested_by
}

allow if {
    input.action in {"hitl:approve", "hitl:reject"}
    some group in input.user.groups
    group in {"admin", "hitl_approvers", "approvers"}
}
