# METADATA
# title: Slack primary owner is deactivated or unmanaged in the identity provider
# description: The Slack workspace primary owner account is deactivated in Slack or missing or inactive
#   in the identity provider, leaving the highest workspace role without an active managed owner.
# custom:
#   id: slack_primary_owner_unmanaged
#   kind: type
#   short: Unmanaged Slack primary owner
#   severity: high
#   step: app_state
#   updated: '2026-12-01'
#   fix:
#   - Transfer Slack workspace primary ownership to an active identity-provider-managed account.
package muster.checks.slack_primary_owner_unmanaged

import rego.v1

_is_human(u) if {
	not u.is_bot
	not u.is_app_user
	u.id != "USLACKBOT"
}

_unmanaged_reason(u) := "is deactivated in Slack" if {
	u.deleted
}

_unmanaged_reason(u) := "is missing or inactive in the identity provider" if {
	not u.deleted
	input.has_active_emails
	_missing_or_inactive(u.email)
}

_missing_or_inactive(email) if {
	email == ""
}

_missing_or_inactive(email) if {
	email != ""
	not email in input.active_emails
}

deny contains finding if {
	some u in input.users
	_is_human(u)
	u.is_primary_owner
	reason := _unmanaged_reason(u)
	finding := {
		"app": "slack",
		"subject": u.subject,
		"severity": "high",
		"item": concat("", ["Slack primary owner ", reason]),
		"raw": u.raw,
	}
}
