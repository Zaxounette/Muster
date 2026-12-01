# METADATA
# title: Suspended accounts still in privileged groups
# description: A suspended app account is still a member of a baseline group that carries app or cloud access.
#   Unsuspending the account restores that access immediately.
# custom:
#   id: suspended_in_privileged_group
#   kind: type
#   short: Suspended in privileged group
#   severity: high
#   step: app_state
#   group: rules
#   updated: '2026-11-28'
#   fix:
#   - Remove the suspended account from the baseline group in the identity provider or app.
package muster.checks.suspended_in_privileged_group

import rego.v1

_state(user) := "archived" if {
	user.archived == true
} else := "suspended"

deny contains finding if {
	some g in input.groups
	some m in g.member_paths
	m.user != null
	_is_inactive(m.user)
	finding := {
		"subject": m.email,
		"item": concat("", [_state(m.user), " in Workspace; still in ", g.key, m.via, g.bound]),
		"severity": "high",
		"app": "workspace",
		"raw": {"group": g.key, "path": m.path, "user": m.user},
	}
}

_is_inactive(user) if {
	user.suspended == true
}

_is_inactive(user) if {
	user.archived == true
}
