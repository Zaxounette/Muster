# METADATA
# title: Profile mappings that read group membership
# description: Okta does not re-evaluate isMemberOfGroup or isMemberOfGroupName expressions when group membership
#   changes, leaving stale values in the downstream app.
# custom:
#   id: mapping_group_expression
#   kind: type
#   short: Mapping reads groups
#   severity: medium
#   step: idp_profile
#   updated: '2026-12-01'
#   fix:
#   - Replace the group expression with Group Push or an attribute set by a rule.
package muster.checks.mapping_group_expression

import rego.v1

deny contains finding if {
	some m in input.mappings
	risky := sort([prop |
		some prop in object.keys(m.properties)
		expr := m.properties[prop]
		contains(expr, "isMemberOfGroup")
	])
	count(risky) > 0
	finding := {
		"app": "idp",
		"subject": concat("", ["mapping ", m.source, " to ", m.target]),
		"item": concat("", ["properties: ", concat(", ", risky)]),
		"severity": "medium",
		"step_kind": "idp_profile",
		"raw": m.raw,
	}
}
