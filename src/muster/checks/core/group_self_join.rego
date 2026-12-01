# METADATA
# title: Baseline groups that people can join without approval
# description: Group membership can grow outside the identity provider. Anyone who joins inherits the access
#   carried by the group, including cloud roles.
# custom:
#   id: group_self_join
#   kind: type
#   short: Group open to join
#   severity: medium
#   step: app_state
#   group: rules
#   updated: '2026-11-30'
#   fix:
#   - Restrict group membership to invited users only.
package muster.checks.group_self_join

import rego.v1

_sev(g) := "high" if {
	g.in_cloud == true
} else := null

_who("ALL_IN_DOMAIN_CAN_JOIN") := "anyone in the domain"

_who("ANYONE_CAN_JOIN") := "anyone"

deny contains finding if {
	some g in input.groups
	g.settings != null
	join := object.get(g.settings, "whoCanJoin", "")
	who := _who(join)
	finding := {
		"subject": g.key,
		"item": concat("", [who, " can join without approval", g.bound]),
		"severity": _sev(g),
		"app": "workspace",
		"raw": g.settings,
	}
}
