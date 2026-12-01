# METADATA
# title: Baseline groups with unexpected owners or managers
# description: A user holds the OWNER or MANAGER role on a baseline-managed app group outside the identity
#   provider push account. Group owners and managers can add or remove members directly in the app, bypassing
#   identity provider rules and lifecycle controls.
# custom:
#   id: group_unexpected_owner
#   kind: type
#   short: Unexpected group owner or manager
#   severity: medium
#   step: app_state
#   group: rules
#   updated: '2026-11-28'
#   fix:
#   - Demote unexpected owners and managers to MEMBER in the app, leaving only the identity provider push
#     account as manager.
package muster.checks.group_unexpected_owner

import rego.v1

_sev(g) := "high" if {
	g.in_cloud == true
} else := null

deny contains finding if {
	some g in input.groups
	some r in g.direct_records
	r.type == "USER"
	r.role in {"OWNER", "MANAGER"}
	r.email != input.okta_api_admin
	finding := {
		"subject": r.email,
		"item": concat("", ["holds ", r.role, " role in ", g.key, g.bound]),
		"severity": _sev(g),
		"app": "workspace",
		"raw": {"group": g.key, "member": r.record},
	}
}
