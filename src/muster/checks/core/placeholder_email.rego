# METADATA
# title: Identity provider users with a placeholder email
# description: An active identity provider user has a placeholder email (such as noemail@ or example.com),
#   usually from an HR import. No app account can join to it, leaving this user's access unverified.
# custom:
#   id: placeholder_email
#   kind: type
#   short: Placeholder email
#   severity: medium
#   step: idp_profile
#   updated: '2026-11-30'
#   fix:
#   - Set the user's real work email in the HR system and re-run the import.
package muster.checks.placeholder_email

import rego.v1

_subj(acc) := acc.email if {
	acc.email != ""
} else := "(empty)"

deny contains finding if {
	some acc in input.accounts
	acc.app == "idp"
	acc.status == "active"
	acc.is_placeholder
	subj := _subj(acc)
	finding := {
		"app": "idp",
		"subject": concat("", ["email ", subj]),
		"item": "a placeholder; no app account can join it",
		"people": [acc.external_id],
		"raw": {"id": acc.external_id, "email": acc.raw_email},
	}
}
