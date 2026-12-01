# METADATA
# title: Cloud Storage bucket IAM bindings outside baseline access
# description: A Google Cloud Storage bucket IAM policy grants direct user access, public allUsers or allAuthenticatedUsers
#   access, domain-wide access, or access via a group containing an inactive or unmanaged member.
# custom:
#   id: gcp_bucket_iam_risk
#   kind: type
#   short: GCS bucket IAM risk
#   severity: high
#   step: app_state
#   updated: '2026-11-29'
#   fix:
#   - Remove direct user, public, domain-wide, or inactive group members from the bucket IAM policy or Google
#     group.
#   - Grant bucket access through a managed baseline group, or accept an approved exception with a waiver.
package muster.checks.gcp_bucket_iam_risk

import rego.v1

_is_active(email) if {
	some a in input.active_emails
	a == email
}

_is_public_or_domain(member) if {
	member in {"allUsers", "allAuthenticatedUsers"}
}

_is_public_or_domain(member) if {
	startswith(member, "domain:")
}

_user_note(u_email) := "out-of-band direct user access on bucket" if {
	_is_active(u_email)
} else := "not active in IdP (leaver, inactive, or external)"

deny contains finding if {
	some b in input.bucket_bindings
	_is_public_or_domain(b.member)
	finding := {
		"app": "gcp",
		"subject": concat("", [b.member, " · gs://", b.bucket]),
		"severity": "high",
		"step_kind": "app_state",
		"item": concat("", [b.member, " has ", b.role, " on gs://", b.bucket]),
		"raw": b.raw,
	}
}

deny contains finding if {
	some b in input.bucket_bindings
	b.user_email != ""
	finding := {
		"app": "gcp",
		"subject": concat("", ["user:", b.user_email, " · gs://", b.bucket]),
		"severity": "high",
		"step_kind": "app_state",
		"item": concat("", ["direct user ", b.user_email, " (", _user_note(b.user_email), ") has ", b.role, " on gs://", b.bucket]),
		"raw": b.raw,
	}
}

deny contains finding if {
	some b in input.bucket_bindings
	b.group_email != ""
	some m_email in b.group_members
	not _is_active(m_email)
	path := concat("", [b.bucket, " -> ", b.group_email, " -> ", m_email])
	finding := {
		"app": "gcp",
		"subject": concat("", [m_email, " via ", b.group_email, " · gs://", b.bucket]),
		"severity": "high",
		"step_kind": "app_state",
		"item": concat("", ["path ", path, " (", b.role, "): member is not active in IdP"]),
		"raw": object.union(b.raw, {"path": path}),
	}
}
