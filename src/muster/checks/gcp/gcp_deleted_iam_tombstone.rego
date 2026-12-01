# METADATA
# title: Deleted IAM tombstones in Google Cloud
# description: 'A Google Cloud organization, folder, or project IAM policy binding still contains a deleted:user:
#   or deleted:serviceAccount: tombstone entry left after account deletion.'
# custom:
#   id: gcp_deleted_iam_tombstone
#   kind: type
#   short: Deleted IAM tombstone
#   severity: low
#   step: app_state
#   updated: '2026-11-28'
#   fix:
#   - Remove the deleted member entry from the IAM policy binding to keep policies clean and avoid confusion.
package muster.checks.gcp_deleted_iam_tombstone

import rego.v1

_is_deleted_tombstone(member) if {
	startswith(member, "deleted:user:")
}

_is_deleted_tombstone(member) if {
	startswith(member, "deleted:serviceAccount:")
}

deny contains finding if {
	some b in input.iam_bindings
	_is_deleted_tombstone(b.member)
	finding := {
		"app": "gcp",
		"subject": concat("", [b.member, " · ", b.role, " on ", b.scope]),
		"item": concat("", ["role ", b.role, " on ", b.scope, b.cond_suffix]),
		"raw": b.raw,
	}
}
