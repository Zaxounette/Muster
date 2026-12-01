# METADATA
# title: Wildcard principalSet bindings in Google Cloud
# description: An IAM policy binding grants a role to a principalSet://.../* wildcard, allowing every identity
#   in the federation pool to reach this Google Cloud role and bypassing group-scoped baselines.
# custom:
#   id: gcp_broad_principalset_wildcard
#   kind: type
#   short: Wildcard principalSet binding
#   severity: high
#   step: app_state
#   updated: '2026-11-29'
#   fix:
#   - Replace the trailing /* wildcard with a specific group or subject principalSet://... path.
#   - If pool-wide access is required, accept the row with a waiver (an owner, a reason, and an end date).
package muster.checks.gcp_broad_principalset_wildcard

import rego.v1

deny contains finding if {
	some b in input.iam_bindings
	startswith(b.member, "principalSet://")
	endswith(b.member, "/*")
	finding := {
		"app": "gcp",
		"subject": concat("", [b.member, " · ", b.role, " on ", b.scope]),
		"severity": "high",
		"step_kind": "app_state",
		"item": concat("", ["wildcard ", b.member, " grants ", b.role, " on ", b.scope, " to every identity in the pool, bypassing group-scoped baselines", b.cond_suffix]),
		"raw": b.raw,
	}
}
