# METADATA
# title: Broad service account impersonation roles in Google Cloud
# description: An IAM policy binding on a Google Cloud organization, folder, or project grants a broad service
#   account impersonation role (Token Creator, Key Admin, or Service Account Admin). Any principal with
#   this binding can impersonate privileged service accounts in that scope and bypass baseline role checks.
# custom:
#   id: gcp_broad_sa_impersonation
#   kind: type
#   short: Broad SA impersonation
#   severity: high
#   step: app_state
#   updated: '2026-11-28'
#   fix:
#   - Scope the impersonation role down to the specific service account resource instead of the project,
#     folder, or organization.
#   - If a broad binding is required, accept the row with a waiver (an owner, a reason, and an end date).
package muster.checks.gcp_broad_sa_impersonation

import rego.v1

_broad_impersonation_roles := {
	"roles/iam.serviceAccountTokenCreator",
	"roles/iam.serviceAccountKeyAdmin",
	"roles/iam.serviceAccountAdmin",
}

_is_broad_scope(scope) if {
	startswith(scope, "projects/")
}

_is_broad_scope(scope) if {
	startswith(scope, "folders/")
}

_is_broad_scope(scope) if {
	startswith(scope, "organizations/")
}

deny contains finding if {
	some b in input.iam_bindings
	not b.early_handled
	b.role in _broad_impersonation_roles
	_is_broad_scope(b.scope)
	finding := {
		"app": "gcp",
		"subject": concat("", [b.member, " · ", b.role, " on ", b.scope]),
		"severity": "high",
		"step_kind": "app_state",
		"item": concat("", ["broad service account impersonation role ", b.role, " on ", b.scope, b.cond_suffix]),
		"raw": b.raw,
	}
}
