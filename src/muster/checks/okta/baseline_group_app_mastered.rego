# METADATA
# title: Baseline groups mastered by an external app
# description: A group that a baseline targets has type APP_GROUP (mastered by Active Directory or an HR
#   app). Okta group rules cannot add or remove members of an APP_GROUP, so joiners and movers never receive
#   the group from Okta.
# custom:
#   id: baseline_group_app_mastered
#   kind: type
#   short: Baseline group is app-mastered
#   severity: high
#   step: rule
#   updated: '2026-12-01'
#   fix:
#   - Target an OKTA_GROUP in the baseline, or manage membership in the mastering source app.
package muster.checks.baseline_group_app_mastered

import rego.v1

deny contains finding if {
	some g in input.groups
	g.name != ""
	g.name in input.baseline_groups
	g.type == "APP_GROUP"
	finding := {
		"app": "idp",
		"subject": g.name,
		"item": "group type is APP_GROUP; Okta group rules cannot manage its membership",
		"severity": "high",
		"step_kind": "rule",
		"raw": g.raw,
	}
}
