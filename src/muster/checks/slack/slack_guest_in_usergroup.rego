# METADATA
# title: Active Slack guests inside baseline user groups
# description: An active single-channel or multi-channel Slack guest is a member of an internal baseline-managed
#   Slack user group, receiving group mentions and associated channel access outside internal membership
#   rules.
# custom:
#   id: slack_guest_in_usergroup
#   kind: type
#   short: Guest in baseline user group
#   severity: high
#   step: app_state
#   updated: '2026-12-01'
#   fix:
#   - Remove the guest account from the internal Slack user group.
package muster.checks.slack_guest_in_usergroup

import rego.v1

_is_active_guest(u) if {
	not u.deleted
	not u.is_bot
	not u.is_app_user
	u.is_guest
}

deny contains finding if {
	some ug in input.usergroups
	some uid in ug.members
	u := input.users[uid]
	_is_active_guest(u)
	finding := {
		"app": "slack",
		"subject": concat("", [u.subject, " in @", ug.handle]),
		"severity": "high",
		"item": concat("", ["active ", u.guest_kind, " is a member of baseline Slack user group @", ug.handle]),
		"raw": {
			"usergroup": ug.raw,
			"guest": u.raw,
		},
	}
}
