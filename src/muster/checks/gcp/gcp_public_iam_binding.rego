# METADATA
# title: Google Cloud roles open to allUsers or allAuthenticatedUsers
# description: 'Any internal user (including movers and leavers outside baselines) can reach this GCP role
#   — root cause: allUsers or allAuthenticatedUsers on the IAM binding. Even when a mover or leaver is removed
#   from their identity provider or workspace group, access stays open.'
# custom:
#   id: gcp_public_iam_binding
#   kind: type
#   short: Public IAM binding
#   severity: high
#   step: app_state
#   updated: '2026-11-28'
#   fix:
#   - Remove allUsers or allAuthenticatedUsers from the IAM binding and grant the role to an identity provider
#     group instead.
#   - If the role is intentionally public, accept the row with a waiver.
package muster.checks.gcp_public_iam_binding

import rego.v1

_is_public(member) if {
	member in {"allUsers", "allAuthenticatedUsers"}
}

deny contains finding if {
	some b in input.iam_bindings
	_is_public(b.member)
	finding := {
		"app": "gcp",
		"subject": concat("", [b.member, " · ", b.role, " on ", b.scope]),
		"severity": "high",
		"item": concat("", ["role ", b.role, " on ", b.scope, b.cond_suffix]),
		"raw": b.raw,
	}
}
