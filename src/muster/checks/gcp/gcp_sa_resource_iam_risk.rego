# METADATA
# title: Service account resource-level IAM risks in Google Cloud
# description: A Google Cloud service account's own resource IAM policy grants serviceAccountTokenCreator,
#   serviceAccountUser, or workloadIdentityUser directly to a user or through a group containing an inactive,
#   leaver, or external member. Resource-level service account bindings are invisible to project-level IAM
#   checks.
# custom:
#   id: gcp_sa_resource_iam_risk
#   kind: type
#   short: SA resource IAM risk
#   severity: high
#   step: app_state
#   updated: '2026-11-29'
#   fix:
#   - Remove the direct user or inactive group member from the service account IAM policy or the Google
#     group.
#   - If access is required, grant it through a managed baseline group and accept any exception with a waiver.
package muster.checks.gcp_sa_resource_iam_risk

import rego.v1

_sa_resource_roles := {
	"roles/iam.serviceAccountTokenCreator",
	"roles/iam.serviceAccountUser",
	"roles/iam.workloadIdentityUser",
}

_is_active(email) if {
	some a in input.active_emails
	a == email
}

_user_note(u_email) := "out-of-band direct user assignment on service account" if {
	_is_active(u_email)
} else := "not active in IdP (leaver, inactive, or external)"

deny contains finding if {
	some b in input.sa_bindings
	b.role in _sa_resource_roles
	b.user_email != ""
	finding := {
		"app": "gcp",
		"subject": concat("", ["user:", b.user_email, " · ", b.sa_email]),
		"severity": "high",
		"step_kind": "app_state",
		"item": concat("", [b.user_email, " has ", b.role, " on ", b.sa_email, " (", _user_note(b.user_email), ")"]),
		"raw": b.raw,
	}
}

deny contains finding if {
	some b in input.sa_bindings
	b.role in _sa_resource_roles
	b.group_email != ""
	some m_email in b.group_members
	not _is_active(m_email)
	path := concat("", [b.sa_email, " -> ", b.group_email, " -> ", m_email])
	finding := {
		"app": "gcp",
		"subject": concat("", [m_email, " via ", b.group_email, " · ", b.sa_email]),
		"severity": "high",
		"step_kind": "app_state",
		"item": concat("", ["path ", path, " (", b.role, "): member is not active in IdP"]),
		"raw": object.union(b.raw, {"path": path}),
	}
}
