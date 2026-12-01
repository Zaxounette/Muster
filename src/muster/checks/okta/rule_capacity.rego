# METADATA
# title: Group rule count near the Okta limit
# description: Okta allows up to 2,000 group rules per org. Once reached, no new group rules can be created.
# custom:
#   id: rule_capacity
#   kind: type
#   short: Rule count near limit
#   severity: low
#   step: rule
#   group: limits
#   updated: '2026-12-01'
#   fix:
#   - Remove obsolete rules that no baseline depends on.
package muster.checks.rule_capacity

import rego.v1

deny contains finding if {
	count(input.rules) > input.rule_limit * 0.9
	finding := {
		"app": "idp",
		"subject": "group rules",
		"item": concat("", [format_int(count(input.rules), 10), " of ", format_int(input.rule_limit, 10), " rules"]),
		"severity": "low",
	}
}
