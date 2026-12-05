package askme.rbac

import rego.v1

test_admin_can_perform_any_action if {
	allow with input as {"user": {"groups": ["admin"]}, "action": "unknown:action"}
}

test_web_search_requires_policy_group if {
	allow with input as {
		"user": {"groups": ["web-search-enabled"]},
		"action": "tool:web_search",
	}
}

test_web_search_denied_without_policy_group if {
	not allow with input as {
		"user": {"groups": ["engineering"]},
		"action": "tool:web_search",
	}
}

test_common_upload_requires_common_permission if {
	allow with input as {
		"user": {
			"groups": [],
			"permissions": {"upload_common": true},
		},
		"action": "document:upload_common",
	}
}

test_private_upload_does_not_accept_common_permission if {
	not allow with input as {
		"user": {
			"groups": [],
			"permissions": {"upload_common": true},
		},
		"action": "document:upload_private",
	}
}

test_document_read_requires_visibility_intersection if {
	allow with input as {
		"user": {"groups": ["engineering"]},
		"action": "document:read",
		"resource": {"visibility_groups": ["engineering"]},
	}
}

test_document_read_denied_without_visibility_groups if {
	not allow with input as {
		"user": {"email": "alice@example.com", "groups": ["engineering"]},
		"action": "document:read",
		"resource": {"visibility_groups": []},
	}
}

test_document_owner_can_read_and_delete_private_document if {
	allow with input as {
		"user": {"email": "alice@example.com", "groups": []},
		"action": "document:delete",
		"resource": {
			"visibility_groups": ["alice@example.com"],
			"uploaded_by": "alice@example.com",
		},
	}
}

test_requester_can_decide_own_hitl_request if {
	allow with input as {
		"user": {"email": "alice@example.com", "groups": []},
		"action": "hitl:approve",
		"resource": {"requested_by": "alice@example.com"},
	}
}

test_empty_identity_cannot_decide_hitl_request if {
	not allow with input as {
		"user": {"email": "", "groups": []},
		"action": "hitl:approve",
		"resource": {"requested_by": ""},
	}
}
