# METADATA
# title: App accounts whose email differs from the identity provider
# description: An active app account has an email unmatched in the identity provider, while its name matches
#   an identity provider user (typically from an unsynced email or username change). Because the join breaks,
#   Muster cannot verify this user's app access and offboarding may miss the account.
# custom:
#   id: email_mismatch
#   kind: type
#   short: Email differs
#   severity: medium
#   step: idp_profile
#   group: people
#   updated: '2026-11-30'
#   fix:
#   - Update the email in the app to match the identity provider.
#   - If the account belongs to a different user, accept the issue with a waiver.
package muster.checks.email_mismatch

import rego.v1

_has_idp_email(acc, accounts) if {
	some e in acc.account_emails
	some u in accounts
	u.app == "idp"
	u.email_key != ""
	u.email_key == e
}

_who(acc) := acc.email if {
	acc.email != ""
} else := acc.external_id

deny contains finding if {
	some acc in input.accounts
	acc.app != "idp"
	acc.status == "active"
	not _has_idp_email(acc, input.accounts)
	acc.normal_name != ""
	matches := [u |
		some u in input.accounts
		u.app == "idp"
		u.status == "active"
		u.normal_name == acc.normal_name
	]
	count(matches) == 1
	person := matches[0]
	who := _who(acc)
	finding := {
		"app": acc.app,
		"subject": concat("", [acc.app, " account ", who]),
		"item": concat("", ["the name matches ", person.email, "; the emails differ"]),
		"people": [person.external_id],
		"raw": {
			"account": {"app": acc.app, "id": acc.external_id, "email": acc.raw_email, "name": acc.name},
			"idp_person": {"id": person.external_id, "email": person.email, "name": person.name},
		},
	}
}
