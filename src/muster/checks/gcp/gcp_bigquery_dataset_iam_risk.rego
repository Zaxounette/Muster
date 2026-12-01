# METADATA
# title: BigQuery dataset ACL risks in Google Cloud
# description: A BigQuery dataset access list grants access directly to a user, to allAuthenticatedUsers,
#   or through a group containing an inactive, leaver, or external member. Dataset ACLs sit outside project-level
#   IAM policies.
# custom:
#   id: gcp_bigquery_dataset_iam_risk
#   kind: type
#   short: BigQuery dataset ACL risk
#   severity: high
#   step: app_state
#   updated: '2026-11-29'
#   fix:
#   - Remove direct user entries, allAuthenticatedUsers, or inactive group members from the BigQuery dataset
#     access list or Google group.
#   - Grant dataset access through a managed baseline group, or accept an approved exception with a waiver.
package muster.checks.gcp_bigquery_dataset_iam_risk

import rego.v1

_is_active(email) if {
	some a in input.active_emails
	a == email
}

_user_note(u_email) := "out-of-band direct user access" if {
	_is_active(u_email)
} else := "not active in IdP (leaver, inactive, or external)"

deny contains finding if {
	some e in input.bq_entries
	e.special in {"allAuthenticatedUsers", "allUsers"}
	finding := {
		"app": "gcp",
		"subject": concat("", [e.special, " · ", e.ds_name]),
		"severity": "high",
		"step_kind": "app_state",
		"item": concat("", [e.special, " has ", e.role, " on BigQuery dataset ", e.ds_name]),
		"raw": e.raw,
	}
}

deny contains finding if {
	some e in input.bq_entries
	e.user_email != ""
	finding := {
		"app": "gcp",
		"subject": concat("", ["user:", e.user_email, " · ", e.ds_name]),
		"severity": "high",
		"step_kind": "app_state",
		"item": concat("", ["direct user ", e.user_email, " (", _user_note(e.user_email), ") has ", e.role, " on BigQuery dataset ", e.ds_name]),
		"raw": e.raw,
	}
}

deny contains finding if {
	some e in input.bq_entries
	e.group_email != ""
	some m_email in e.group_members
	not _is_active(m_email)
	path := concat("", [e.ds_name, " -> ", e.group_email, " -> ", m_email])
	finding := {
		"app": "gcp",
		"subject": concat("", [m_email, " via ", e.group_email, " · ", e.ds_name]),
		"severity": "high",
		"step_kind": "app_state",
		"item": concat("", ["path ", path, " (", e.role, "): member is not active in IdP"]),
		"raw": object.union(e.raw, {"path": path}),
	}
}
