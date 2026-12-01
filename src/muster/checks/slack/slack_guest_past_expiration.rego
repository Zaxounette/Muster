# METADATA
# title: Active Slack guests past their expiration date
# description: An active Slack guest has a guest_expiration_ts in the past, yet the account is still not
#   deactivated.
# custom:
#   id: slack_guest_past_expiration
#   kind: type
#   short: Guest past expiration
#   severity: high
#   step: app_state
#   updated: '2026-12-01'
#   fix:
#   - Deactivate the expired guest account in Slack, or extend its expiration date if external access is
#     still approved.
package muster.checks.slack_guest_past_expiration

import rego.v1

_is_active_guest(u) if {
	not u.deleted
	not u.is_bot
	not u.is_app_user
	u.id != "USLACKBOT"
	u.is_guest
}

deny contains finding if {
	some u in input.users
	_is_active_guest(u)
	u.guest_expiration_ts != null
	u.guest_expiration_ts > 0
	u.guest_expiration_ts < input.now_ts
	finding := {
		"app": "slack",
		"subject": u.subject,
		"item": concat("", ["active ", u.guest_kind, " expired at ", format_int(floor(u.guest_expiration_ts), 10)]),
		"raw": u.raw,
	}
}
