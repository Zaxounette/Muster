# METADATA
# title: Suspended accounts that still hold a paid app license
# description: A suspended or archived account still holds a paid app license seat. Reclaiming the seat
#   frees licensing cost and ensures no paid services remain attached.
# custom:
#   id: suspended_holds_license
#   kind: type
#   short: Suspended holds license
#   severity: low
#   step: app_state
#   group: people
#   updated: '2026-11-28'
#   fix:
#   - Unassign the paid license from the suspended account.
package muster.checks.suspended_holds_license

import rego.v1

deny contains finding if {
	input.licenses_checked == true
	some u in input.users
	u.suspended
	count(u.licenses) > 0
	finding := {
		"subject": u.email,
		"item": concat("", ["suspended user still holds Workspace license (", u.skus, ")"]),
		"severity": "low",
		"app": "workspace",
		"raw": {"user": u.raw, "licenses": u.licenses},
	}
}
