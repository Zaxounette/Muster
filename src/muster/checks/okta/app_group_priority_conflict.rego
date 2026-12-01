# METADATA
# title: App group priority conflicts on user profiles
# description: An active user belongs to two or more Okta groups assigned to the same app with conflicting
#   profile attributes such as orgUnitPath or license SKU. Okta applies the higher-priority group, which
#   can silently keep old values on mover transitions.
# custom:
#   id: app_group_priority_conflict
#   kind: type
#   short: App group priority conflict
#   severity: medium
#   step: idp_profile
#   updated: '2026-12-01'
#   fix:
#   - Align the conflicting group profile attributes, or update app group priority order in Okta.
package muster.checks.app_group_priority_conflict

import rego.v1

_conflict_attrs := ["orgUnitPath", "licenses", "license", "sku"]

_has_conflict(groups, attr) if {
	vals := {v |
		some g in groups
		v := object.get(g.norm_attrs, attr, "")
		v != ""
	}
	count(vals) > 1
}

deny contains finding if {
	some person in input.priority_candidates
	count(person.member_groups) >= 2
	conflicts := [attr |
		some attr in _conflict_attrs
		_has_conflict(person.member_groups, attr)
	]
	count(conflicts) > 0
	gnames := [g.name | some g in person.member_groups]
	winner := gnames[0]
	finding := {
		"app": "idp",
		"subject": concat("", [input.app_label, " · ", person.label]),
		"item": concat("", ["conflicting ", concat(", ", conflicts), " across ", concat(", ", gnames), "; priority ", winner, " wins"]),
		"severity": "medium",
		"step_kind": "idp_profile",
		"people": [person.id],
		"raw": {
			"app": input.app_label,
			"user": person.raw_user,
			"conflicts": conflicts,
			"groups": [g.raw | some g in person.member_groups],
		},
	}
}
