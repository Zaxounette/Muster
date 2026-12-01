# METADATA
# title: App super admins without 2-step verification
# description: A cloud app super admin does not have 2-step verification enrolled. Because super admins
#   can bypass SSO, a password-only super admin account is a direct takeover path.
# custom:
#   id: break_glass_no_2sv
#   kind: type
#   short: Super admin without 2SV
#   severity: high
#   step: app_state
#   group: people
#   updated: '2026-11-28'
#   fix:
#   - Enroll the super admin account in hardware key or authenticator 2-step verification immediately.
package muster.checks.break_glass_no_2sv

import rego.v1

deny contains finding if {
	some u in input.users
	u.is_admin == true
	u.is_enrolled_in_2sv == false
	finding := {
		"subject": u.email,
		"item": "Workspace Super Admin has 2-step verification off",
		"severity": "high",
		"app": "workspace",
		"raw": u.raw,
	}
}
