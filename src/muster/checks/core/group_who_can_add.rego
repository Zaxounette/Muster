# METADATA
# title: Baseline groups allowing member additions outside push
# description: Group owners or members can add users directly in the app. Anyone added this way receives
#   the group's access (including cloud roles) outside the identity provider.
# custom:
#   id: group_who_can_add
#   kind: type
#   short: Members added past push
#   severity: medium
#   step: app_state
#   group: rules
#   updated: '2026-11-30'
#   fix:
#   - Restrict member additions to managers and keep membership managed by identity provider push.
package muster.checks.group_who_can_add

import rego.v1

_sev(g) := "high" if {
	g.in_cloud == true
} else := null

_who_add(moderate, add) := "anyone in the group" if {
	moderate == "ALL_MEMBERS"
} else := "anyone in the group" if {
	add == "ALL_MEMBERS_CAN_ADD"
} else := "owners and managers" if {
	moderate == "OWNERS_AND_MANAGERS"
} else := "owners"

deny contains finding if {
	some g in input.groups
	g.settings != null
	moderate := object.get(g.settings, "whoCanModerateMembers", "")
	add := object.get(g.settings, "whoCanAdd", "")
	_is_open_add(moderate, add)
	who_add := _who_add(moderate, add)
	finding := {
		"subject": g.key,
		"item": concat("", [who_add, " can add members outside the push", g.bound]),
		"severity": _sev(g),
		"app": "workspace",
		"raw": g.settings,
	}
}

_is_open_add(moderate, _) if {
	moderate in {"ALL_MEMBERS", "OWNERS_AND_MANAGERS", "OWNERS_ONLY"}
}

_is_open_add(_, add) if {
	add in {"ALL_MEMBERS_CAN_ADD", "ALL_OWNERS_CAN_ADD"}
}
