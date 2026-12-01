# METADATA
# title: App user provisioning sync errors in Okta
# description: Okta reports a user's app assignment in OUT_OF_SYNC or ERROR state, such as an exhausted
#   license pool, an invalid org unit path, or a conflicting unmanaged account. Provisioning and deprovisioning
#   updates for that user do not reach the app.
# custom:
#   id: app_user_sync_error
#   kind: type
#   short: App sync error
#   severity: high
#   step: push
#   group: apps
#   updated: '2026-12-01'
#   fix:
#   - Open the app's Assignments tab in Okta and read the sync error message for the user.
#   - Fix the underlying cause (such as license availability, org unit path, or conflicting account) and
#     retry provisioning.
package muster.checks.app_user_sync_error

import rego.v1

_sync_error(u) if {
	u.sync_state in {"OUT_OF_SYNC", "ERROR"}
}

_sync_error(u) if {
	u.status == "ERROR"
}

_format_item(u) := u.state_label if {
	u.status_message == ""
}

_format_item(u) := concat("", [u.state_label, ": ", u.status_message]) if {
	u.status_message != ""
}

deny contains finding if {
	some u in input.app_users
	_sync_error(u)
	finding := {
		"app": "idp",
		"subject": concat("", [u.label, " (", u.app_name, ")"]),
		"item": _format_item(u),
		"severity": "high",
		"step_kind": "push",
		"people": u.people,
		"raw": {
			"app": u.app_name,
			"app_id": u.app_id,
			"assignment": u.raw,
		},
	}
}
