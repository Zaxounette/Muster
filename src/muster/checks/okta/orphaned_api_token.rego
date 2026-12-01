# METADATA
# title: Okta API tokens whose creator is inactive or missing
# description: An active Okta SSWS API token is bound to a user account that is suspended, deprovisioned,
#   or missing. If the creator is suspended, the token keeps its admin privileges; if deactivated, integrations
#   using it break.
# custom:
#   id: orphaned_api_token
#   kind: type
#   short: Orphaned API token
#   severity: high
#   step: idp_profile
#   group: apps
#   updated: '2026-12-01'
#   fix:
#   - Revoke the API token in Okta under Security, API, Tokens.
#   - Replace any active integration with an OAuth 2.0 service app using read-only scopes.
package muster.checks.orphaned_api_token

import rego.v1

_creator_issue(tok) := item if {
	tok.user_status == "missing"
	item := "creator missing in Okta"
}

_creator_issue(tok) := item if {
	tok.user_status != "missing"
	tok.user_status != "active"
	item := concat("", ["creator ", tok.user_label, " is ", tok.user_status])
}

deny contains finding if {
	some tok in input.api_tokens
	item := _creator_issue(tok)
	finding := {
		"app": "idp",
		"subject": tok.name,
		"item": item,
		"severity": "high",
		"step_kind": "idp_profile",
		"people": tok.people,
		"raw": {
			"token": tok.safe_raw,
			"user": {
				"id": tok.user_id,
				"status": tok.user_status,
			},
		},
	}
}
