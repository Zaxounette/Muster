# METADATA
# title: Baseline targets a dynamic group
# description: A baseline-managed app group is configured as a dynamic group. The identity provider push
#   cannot manage dynamic group membership, so access silently depends on app profile attribute rules instead
#   of the identity provider.
# custom:
#   id: group_is_dynamic
#   kind: type
#   short: Baseline targets dynamic group
#   severity: medium
#   step: app_state
#   group: rules
#   updated: '2026-11-28'
#   fix:
#   - Replace the dynamic group with a standard static group managed by the identity provider push, or remove
#     it from the baseline.
package muster.checks.group_is_dynamic

import rego.v1

_sev(g) := "high" if {
	g.in_cloud == true
} else := null

deny contains finding if {
	some g in input.groups
	g.dynamic_meta != null
	finding := {
		"subject": g.key,
		"item": concat("", ["is a Google Dynamic Group; Okta Group Push cannot manage membership", g.bound]),
		"severity": _sev(g),
		"app": "workspace",
		"raw": g.dynamic_meta,
	}
}
