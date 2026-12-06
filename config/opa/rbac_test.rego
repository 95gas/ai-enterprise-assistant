package askme.rbac

import rego.v1

test_requester_cannot_approve_self if {
    not allow with input as {
        "action": "hitl:approve",
        "user": {"email": "requester@example.com", "groups": ["hitl_approvers"]},
        "resource": {"requested_by": "requester@example.com"},
    }
}

test_approver_can_approve_another_users_request if {
    allow with input as {
        "action": "hitl:approve",
        "user": {"email": "approver@example.com", "groups": ["hitl_approvers"]},
        "resource": {"requested_by": "requester@example.com"},
    }
}

test_admin_cannot_approve_self if {
    not allow with input as {
        "action": "hitl:approve",
        "user": {"email": "admin@example.com", "groups": ["admin"]},
        "resource": {"requested_by": "admin@example.com"},
    }
}

test_admin_can_approve_another_users_request if {
    allow with input as {
        "action": "hitl:approve",
        "user": {"email": "admin@example.com", "groups": ["admin"]},
        "resource": {"requested_by": "requester@example.com"},
    }
}

test_unprivileged_user_cannot_approve if {
    not allow with input as {
        "action": "hitl:approve",
        "user": {"email": "other@example.com", "groups": []},
        "resource": {"requested_by": "requester@example.com"},
    }
}

test_admin_cannot_bypass_policy_for_unknown_action if {
    not allow with input as {
        "action": "unknown:dangerous-action",
        "user": {"email": "admin@example.com", "groups": ["admin"]},
        "resource": {},
    }
}

test_filesystem_access_requires_entitlement if {
    allow with input as {
        "action": "tool:filesystem",
        "user": {"email": "filesystem@example.com", "groups": ["filesystem-access-enabled"]},
    }
}

test_filesystem_access_is_denied_without_entitlement if {
    not allow with input as {
        "action": "tool:filesystem",
        "user": {"email": "basic@example.com", "groups": []},
    }
}
