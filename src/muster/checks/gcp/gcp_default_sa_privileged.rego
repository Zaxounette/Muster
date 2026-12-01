# METADATA
# title: Default Google Cloud service accounts with Owner or Editor
# description: 'Users who can launch workloads or actAs in a project inherit project-wide Editor or Owner
#   past their baseline. Root cause: the default Compute Engine or App Engine service account still holds
#   roles/editor or roles/owner.'
# custom:
#   id: gcp_default_sa_privileged
#   kind: type
#   short: Privileged default SA
#   severity: high
#   step: app_state
#   updated: '2026-11-29'
#   fix:
#   - Replace roles/editor or roles/owner on the default service account with least-privilege roles, or
#     disable the default service account.
#   - If a workload still requires it temporarily, accept the row with a waiver (an owner, a reason, and
#     an end date).
package muster.checks.gcp_default_sa_privileged

import rego.v1

_primitive_roles := {"roles/owner", "roles/editor"}

_is_default_sa_email(sa_email) if {
	endswith(sa_email, "-compute@developer.gserviceaccount.com")
}

_is_default_sa_email(sa_email) if {
	endswith(sa_email, "@appspot.gserviceaccount.com")
}

deny contains finding if {
	some b in input.iam_bindings
	not b.early_handled
	b.role in _primitive_roles
	startswith(b.member_lower, "serviceaccount:")
	sa_email := trim_space(substring(b.member_lower, count("serviceaccount:"), -1))
	_is_default_sa_email(sa_email)
	finding := {
		"app": "gcp",
		"subject": concat("", [b.member, " · ", b.role, " on ", b.scope]),
		"severity": "high",
		"step_kind": "app_state",
		"item": concat("", ["users who can launch workloads or actAs in ", b.scope, " inherit ", b.role, " past their baseline — root cause: default service account holds ", b.role, b.cond_suffix]),
		"raw": b.raw,
	}
}
