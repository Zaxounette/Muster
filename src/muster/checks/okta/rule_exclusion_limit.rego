# METADATA
# title: Group rules near the Okta exclusion limit
# description: Okta limits each group rule to 100 excluded users. A rule at the limit cannot accept additional
#   exclusions.
# custom:
#   id: rule_exclusion_limit
#   kind: type
#   short: Rule near exclusion limit
#   severity: low
#   step: rule
#   group: limits
#   updated: '2026-12-01'
#   fix:
#   - Remove unnecessary exclusions, or refine the rule expression so it no longer matches those users.
package muster.checks.rule_exclusion_limit

import rego.v1

deny contains finding if {
	some rule in input.rules
	count(rule.baseline_groups) > 0
	count(rule.excluded) >= input.exclusion_limit * 0.9
	finding := {
		"app": "idp",
		"subject": concat("", ["rule ", rule.name]),
		"item": concat("", [format_int(count(rule.excluded), 10), " of ", format_int(input.exclusion_limit, 10), " excluded people"]),
		"severity": "low",
		"step_kind": "rule",
		"raw": {
			"rule": {
				"id": rule.id,
				"name": rule.name,
			},
			"excluded": count(rule.excluded),
		},
	}
}
