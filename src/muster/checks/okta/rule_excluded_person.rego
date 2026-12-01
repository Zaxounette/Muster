# METADATA
# title: Users excluded from a group rule
# description: Removing a user manually from a rule-managed group places them on the rule's exclusion list.
#   Okta will not re-add them even when they match the rule again, causing baselines expecting that access
#   to fail.
# custom:
#   id: rule_excluded_person
#   kind: type
#   short: Excluded from a rule
#   severity: medium
#   step: rule
#   updated: '2026-12-01'
#   fix:
#   - If the user should have the access, remove them from the rule's exclusion list in Okta.
#   - Otherwise, update the baseline or user attributes so the access is no longer expected.
package muster.checks.rule_excluded_person

import rego.v1

deny contains finding if {
	some rule in input.rules
	count(rule.baseline_groups) > 0
	some uid in rule.excluded
	person := input.people_by_id[uid]
	person.status == "active"
	finding := {
		"app": "idp",
		"subject": person.label,
		"item": concat("", ["excluded from rule ", rule.name, ", which fills ", concat(", ", rule.baseline_groups), "; the rule does not add them back"]),
		"step_kind": "rule",
		"people": [uid],
		"raw": {
			"rule": {
				"id": rule.id,
				"name": rule.name,
				"status": rule.status,
				"groupIds": rule.target_ids,
			},
			"excluded": uid,
		},
	}
}
