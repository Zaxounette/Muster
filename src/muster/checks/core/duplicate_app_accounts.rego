# METADATA
# title: Apps with two accounts for one email
# description: An app has two or more active accounts with the same email (letter case is ignored). Muster
#   joins one of them; the other keeps access that nobody checks.
# custom:
#   id: duplicate_app_accounts
#   kind: type
#   short: Two accounts for one email
#   severity: medium
#   step: app_state
#   group: people
#   updated: '2026-11-18'
#   fix:
#   - Keep one account in the app and remove the others.
package muster.checks.duplicate_app_accounts

import rego.v1

_app_email_pairs contains [acc.app, acc.email_key] if {
	some acc in input.accounts
	acc.app != "idp"
	acc.status == "active"
	acc.email_key != ""
}

deny contains finding if {
	some pair in _app_email_pairs
	app := pair[0]
	email := pair[1]
	found := sort([acc.external_id |
		some acc in input.accounts
		acc.app == app
		acc.status == "active"
		acc.email_key == email
	])
	count(found) >= 2
	people := [u.external_id |
		some u in input.accounts
		u.app == "idp"
		u.email_key == email
	]
	finding := {
		"app": app,
		"subject": concat("", [app, " accounts ", email]),
		"item": concat("", [format_int(count(found), 10), " active accounts: ", concat(", ", found)]),
		"people": people,
		"raw": {"app": app, "email": email, "accounts": found},
	}
}
