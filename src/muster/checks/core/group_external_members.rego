# METADATA
# title: Baseline groups with external members
# description: External accounts belong to a baseline-granted group and inherit all access the group carries,
#   including cloud permissions.
# custom:
#   id: group_external_members
#   kind: type
#   short: External member
#   severity: medium
#   step: app_state
#   group: rules
#   updated: '2026-11-30'
#   fix:
#   - Remove external accounts from the group, or move external access to a dedicated group.
package muster.checks.group_external_members

import rego.v1

_sev(g) := "high" if {
	g.in_cloud == true
} else := null

deny contains finding if {
	some g in input.groups
	some m in g.member_paths
	not m.domain in input.internal_domains
	finding := {
		"subject": m.email,
		"item": concat("", ["in ", g.key, m.via, g.bound, " · ", input.classified_note]),
		"severity": _sev(g),
		"app": "workspace",
		"raw": {"group": g.key, "path": m.path, "member": m.record},
	}
}

_seen_external(g) := {m.email |
	some m in g.member_paths
	not m.domain in input.internal_domains
}

deny contains finding if {
	some g in input.groups
	seen := _seen_external(g)
	some r in g.direct_records
	r.type == "GROUP"
	not r.domain in input.internal_domains
	not r.email in seen
	finding := {
		"subject": r.email,
		"item": concat("", ["external group in ", g.key, g.bound, " · ", input.classified_note]),
		"severity": _sev(g),
		"app": "workspace",
		"raw": {"group": g.key, "member": r.record},
	}
}
