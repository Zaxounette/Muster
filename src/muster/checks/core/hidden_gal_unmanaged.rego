# METADATA
# title: Active unmanaged accounts hidden from the directory address list
# description: An active app account is not active in the identity provider and is hidden from the Global
#   Address List, making it harder to spot during audits.
# custom:
#   id: hidden_gal_unmanaged
#   kind: type
#   short: Hidden from address list
#   severity: medium
#   step: app_state
#   group: people
#   updated: '2026-11-28'
#   fix:
#   - Suspend or delete the unmanaged account, or restore it to the address list if it is legitimate.
package muster.checks.hidden_gal_unmanaged

import rego.v1

deny contains finding if {
	input.has_active_emails == true
	some u in input.users
	not u.suspended
	u.include_in_gal == false
	not u.email in input.active_emails
	finding := {
		"subject": u.email,
		"item": "active unmanaged or leaver account is hidden from the Global Address List",
		"severity": "medium",
		"app": "workspace",
		"raw": u.raw,
	}
}
