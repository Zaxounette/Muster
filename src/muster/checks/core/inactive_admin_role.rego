# METADATA
# title: Inactive accounts that still hold an admin role
# description: A suspended, archived, or deprovisioned account still holds an admin role in the identity
#   provider or an app. Restoring the account immediately restores full admin power.
# custom:
#   id: inactive_admin_role
#   kind: type
#   short: Inactive admin role
#   severity: high
#   step: app_state
#   group: people
#   updated: '2026-11-28'
#   fix:
#   - Remove all admin role assignments from the inactive account before or during offboarding.
package muster.checks.inactive_admin_role

import rego.v1

deny contains finding if {
	some u in input.users
	u.inactive == true
	u.privilege != ""
	finding := {
		"subject": u.email,
		"item": concat("", [u.state, " in Workspace; still holds ", u.privilege]),
		"severity": "high",
		"app": "workspace",
		"raw": {"user": u.raw, "admin": u.admin_info},
	}
}
