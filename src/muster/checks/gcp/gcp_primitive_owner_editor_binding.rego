# METADATA
# title: Standing Owner or Editor bindings in Google Cloud
# description: A standing full-scope roles/owner (can modify IAM policies outside the identity provider
#   and baselines) or roles/editor (broad write access across every service, past any service-scoped baseline)
#   is bound to a user or group without an approved, expiring exception.
# custom:
#   id: gcp_primitive_owner_editor_binding
#   kind: type
#   short: Standing Owner or Editor
#   severity: high
#   step: app_state
#   updated: '2026-11-29'
#   fix:
#   - Replace roles/owner or roles/editor with service-scoped predefined roles granted through an identity
#     provider group.
#   - If standing Owner or Editor access is required, accept the row with a waiver (an owner, a reason,
#     and an end date).
package muster.checks.gcp_primitive_owner_editor_binding

import rego.v1

_primitive_roles := {"roles/owner", "roles/editor"}

_is_user_or_group(member) if {
	startswith(member, "user:")
}

_is_user_or_group(member) if {
	startswith(member, "group:")
}

_primitive_item(b) := concat("", ["standing roles/owner on ", b.scope, " can modify IAM policies outside the identity provider and baselines", b.cond_suffix]) if {
	b.role == "roles/owner"
} else := concat("", ["standing ", b.role, " on ", b.scope, " grants broad write access across every service, past any service-scoped baseline", b.cond_suffix])

deny contains finding if {
	some b in input.iam_bindings
	not b.early_handled
	b.role in _primitive_roles
	_is_user_or_group(b.member)
	finding := {
		"app": "gcp",
		"subject": concat("", [b.member, " · ", b.role, " on ", b.scope]),
		"severity": "high",
		"step_kind": "app_state",
		"item": _primitive_item(b),
		"raw": b.raw,
	}
}
