# METADATA
# title: Custom IAM roles with privilege-escalation permissions in Google Cloud
# description: A custom IAM role bound in Google Cloud includes permissions that allow privilege escalation
#   or credential minting (such as *.setIamPolicy, iam.serviceAccounts.actAs, iam.serviceAccounts.getAccessToken,
#   iam.serviceAccountKeys.create, or cloudbuild.builds.create).
# custom:
#   id: gcp_custom_role_escalation
#   kind: type
#   short: Escalatable custom IAM role
#   severity: high
#   step: app_state
#   updated: '2026-11-29'
#   fix:
#   - Remove the privilege-escalation permissions from the custom role definition, or replace it with a
#     scoped predefined role.
#   - If the custom role requires these permissions, accept the row with a waiver (an owner, a reason, and
#     an end date).
package muster.checks.gcp_custom_role_escalation

import rego.v1

_is_custom_role_prefix(role) if {
	startswith(role, "organizations/")
}

_is_custom_role_prefix(role) if {
	startswith(role, "projects/")
}

deny contains finding if {
	some b in input.iam_role_bindings
	_is_custom_role_prefix(b.role)
	contains(b.role, "/roles/")
	count(b.custom_escalation_perms) > 0
	finding := {
		"app": "gcp",
		"subject": concat("", [b.role, " on ", b.scope]),
		"severity": "high",
		"step_kind": "app_state",
		"item": concat("", ["bound custom role includes ", concat(", ", b.custom_escalation_perms), ", allowing users to escalate past their baseline", b.cond_suffix]),
		"raw": b.raw,
	}
}
