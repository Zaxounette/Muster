# METADATA
# title: Active Slack guests with no expiration date
# description: An active single-channel or multi-channel Slack guest has no guest_expiration_ts set, granting
#   unbounded external access until manually removed.
# custom:
#   id: slack_guest_no_expiration
#   kind: type
#   short: Guest with no expiration
#   severity: medium
#   step: app_state
#   updated: '2026-12-01'
#   fix:
#   - Set a guest expiration date in Slack user settings, or deactivate the guest account if access is no
#     longer needed.
package muster.checks.slack_guest_no_expiration

import rego.v1

_is_active_guest(u) if {
	not u.deleted
	not u.is_bot
	not u.is_app_user
	u.id != "USLACKBOT"
	u.is_guest
}

_no_expiration(u) if {
	u.guest_expiration_ts == null
}

_no_expiration(u) if {
	u.guest_expiration_ts <= 0
}

deny contains finding if {
	some u in input.users
	_is_active_guest(u)
	_no_expiration(u)
	finding := {
		"app": "slack",
		"subject": u.subject,
		"item": concat("", ["active ", u.guest_kind, " has no guest_expiration_ts"]),
		"raw": u.raw,
	}
}
