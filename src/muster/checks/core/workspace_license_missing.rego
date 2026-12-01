# METADATA
# title: Active baseline users without an app license
# description: An active user covered by a baseline has no paid app license assigned, so they cannot use
#   the app's services despite holding group access.
# custom:
#   id: workspace_license_missing
#   kind: type
#   short: Missing app license
#   severity: high
#   step: app_state
#   group: people
#   updated: '2026-11-28'
#   fix:
#   - Assign the required app license to the user, or check automatic licensing rules.
package muster.checks.workspace_license_missing

import rego.v1

deny contains finding if {
	input.licenses_checked == true
	some u in input.users
	not u.suspended
	u.email in input.baseline_members
	count(u.licenses) == 0
	finding := {
		"subject": u.email,
		"item": "active baseline user has no Workspace license assigned",
		"severity": "high",
		"app": "workspace",
		"raw": {"user": u.raw, "licenses": u.licenses},
	}
}
