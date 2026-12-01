# METADATA
# title: Project-wide SSH keys in Compute Engine metadata
# description: Compute Engine commonInstanceMetadata defines project-wide ssh-keys that grant direct SSH
#   access to virtual machines outside the identity provider, groups, and IAM policies, and persist after
#   offboarding.
# custom:
#   id: gcp_project_ssh_metadata_key
#   kind: type
#   short: Project-wide SSH metadata key
#   severity: high
#   step: app_state
#   updated: '2026-11-29'
#   fix:
#   - Remove project-wide ssh-keys from Compute Engine metadata and enforce OS Login with IAM group bindings.
#   - If a break-glass SSH key is required, accept the row with a waiver (an owner, a reason, and an end
#     date).
package muster.checks.gcp_project_ssh_metadata_key

import rego.v1

_is_active_local(local_name) if {
	some a in input.active_locals
	a == local_name
}

_note(username) := "matches active user local name; bypasses IAM" if {
	_is_active_local(lower(username))
} else := "unmanaged or leaver username; bypasses IAM and persists after offboarding"

deny contains finding if {
	some e in input.ssh_entries
	e.meta_key in {"ssh-keys", "sshKeys"}
	finding := {
		"app": "gcp",
		"subject": concat("", [e.username, " · ", e.project]),
		"severity": "high",
		"step_kind": "app_state",
		"item": concat("", ["project-wide Compute ", e.meta_key, " entry for ", e.username, " (", _note(e.username), ")"]),
		"raw": e.raw,
	}
}
