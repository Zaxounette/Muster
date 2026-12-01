# METADATA
# title: Active accounts with no sign-in for more than 90 days
# description: An active account in the identity provider or an app has not signed in for more than 90 days,
#   or was created more than 90 days ago and never signed in. Forgotten test, demo, or contractor accounts
#   outside baselines remain active entry points.
# custom:
#   id: dormant_active_account
#   kind: type
#   short: Dormant active account
#   severity: medium
#   step: idp_profile
#   group: people
#   updated: '2026-11-28'
#   fix:
#   - Confirm with the account owner or manager if the account is still needed.
#   - Suspend or deactivate the account if it is unused.
package muster.checks.dormant_active_account

import rego.v1

_who(acc) := acc.email if {
	acc.email != ""
} else := acc.external_id

_people(acc) := [acc.external_id] if {
	acc.app == "idp"
} else := []

deny contains finding if {
	some acc in input.accounts
	acc.status == "active"
	acc.app in {"idp", "workspace"}
	acc.dormant_reason != ""
	who := _who(acc)
	finding := {
		"app": acc.app,
		"subject": concat("", [acc.app, " account ", who]),
		"item": acc.dormant_reason,
		"people": _people(acc),
		"severity": "medium",
		"raw": acc.dormant_raw,
	}
}
