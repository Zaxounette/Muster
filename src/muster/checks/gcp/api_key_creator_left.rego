# METADATA
# title: API keys created by departed users
# description: An API key is still active, but its creator is no longer active in the identity provider.
#   Copies of the key continue to work. Note that deleted Google API keys can remain valid for up to ~30
#   minutes after deletion.
# custom:
#   id: api_key_creator_left
#   kind: type
#   short: API key from a leaver
#   severity: medium
#   step: app_state
#   updated: '2026-11-30'
#   fix:
#   - Identify what uses the key, issue a restricted replacement key, and delete the old key.
#   - If the key must remain active, accept the issue with a waiver naming its new owner.
package muster.checks.api_key_creator_left

import rego.v1

_is_active(email) if {
	some a in input.active_emails
	a == email
}

_creator_left(email) if {
	email != ""
	contains(email, "@")
	not endswith(email, ".gserviceaccount.com")
	not _is_active(email)
}

deny contains finding if {
	some k in input.api_keys
	_creator_left(k.creator_email)
	finding := {
		"app": "gcp",
		"subject": concat("", ["API key ", k.display_or_id]),
		"item": concat("", ["in ", input.project, "; made by ", k.creator, ", who is not an active person"]),
		"raw": k.raw,
	}
}
