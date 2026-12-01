# METADATA
# title: Deactivated Slack accounts that still hold admin flags
# description: A deactivated Slack account still carries is_admin, is_owner, or is_primary_owner flags.
#   Reactivating the account immediately restores privileged Slack workspace access.
# custom:
#   id: slack_inactive_admin_role
#   kind: type
#   short: Inactive Slack admin flag
#   severity: high
#   step: app_state
#   updated: '2026-12-01'
#   fix:
#   - Demote the deactivated account from admin and owner roles in Slack workspace settings.
package muster.checks.slack_inactive_admin_role

import rego.v1

_is_human(u) if {
	not u.is_bot
	not u.is_app_user
	u.id != "USLACKBOT"
}

_admin_flags(u) := flags if {
	f1 := [l | u.is_primary_owner; l := "primary owner"]
	f2 := [l | u.is_owner; l := "owner"]
	f3 := [l | u.is_admin; l := "admin"]
	flags := array.concat(array.concat(f1, f2), f3)
}

deny contains finding if {
	some u in input.users
	_is_human(u)
	u.deleted
	flags := _admin_flags(u)
	count(flags) > 0
	finding := {
		"app": "slack",
		"subject": u.subject,
		"severity": "high",
		"item": concat("", ["deactivated Slack account still holds ", concat(", ", flags), " flag(s)"]),
		"raw": u.raw,
	}
}
