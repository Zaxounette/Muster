# METADATA
# title: Group rules near the Okta target group limit
# description: Okta limits each group rule to 100 target groups. A rule at the limit cannot add new target
#   groups.
# custom:
#   id: rule_targets
#   kind: type
#   short: Rule near target limit
#   severity: low
#   step: rule
#   group: limits
#   updated: '2026-12-01'
#   fix:
#   - Split the rule before it reaches the 100-group limit.
package muster.checks.rule_targets

import rego.v1

deny contains finding if {
	some rule in input.rules
	rule.target_count > input.target_limit * 0.9
	finding := {
		"app": "idp",
		"subject": concat("", ["rule ", rule.name]),
		"item": concat("", [format_int(rule.target_count, 10), " of ", format_int(input.target_limit, 10), " target groups"]),
		"severity": "low",
		"raw": rule.raw,
	}
}
