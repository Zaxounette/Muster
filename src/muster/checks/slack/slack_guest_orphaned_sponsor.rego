# METADATA
# title: Active Slack guests whose sponsor left
# description: An active Slack guest was invited by a user (guest_invited_by) whose Slack account is deactivated
#   or whose identity provider account is no longer active.
# custom:
#   id: slack_guest_orphaned_sponsor
#   kind: type
#   short: Guest with orphaned sponsor
#   severity: medium
#   step: app_state
#   updated: '2026-12-01'
#   fix:
#   - Assign a new active sponsor to the guest in Slack, or deactivate the guest account if no sponsor owns
#     it.
package muster.checks.slack_guest_orphaned_sponsor

import rego.v1

_is_active_guest(u) if {
	not u.deleted
	not u.is_bot
	not u.is_app_user
	u.id != "USLACKBOT"
	u.is_guest
}

_sponsor_issue(sponsor_id) := result if {
	not sponsor_id in object.keys(input.users)
	result := {
		"reason": "sponsor missing or deleted in Slack",
		"who": sponsor_id,
		"sponsor_raw": null,
	}
}

_sponsor_issue(sponsor_id) := result if {
	sponsor := input.users[sponsor_id]
	sponsor.deleted
	who := _sponsor_label(sponsor, sponsor_id)
	result := {
		"reason": "sponsor deactivated in Slack",
		"who": who,
		"sponsor_raw": sponsor.raw,
	}
}

_sponsor_issue(sponsor_id) := result if {
	sponsor := input.users[sponsor_id]
	not sponsor.deleted
	input.has_active_emails
	sponsor.email != ""
	not sponsor.email in input.active_emails
	result := {
		"reason": "sponsor inactive in identity provider",
		"who": sponsor.email,
		"sponsor_raw": sponsor.raw,
	}
}

_sponsor_label(sponsor, _) := sponsor.email if {
	sponsor.email != ""
}

_sponsor_label(sponsor, fallback) := fallback if {
	sponsor.email == ""
}

deny contains finding if {
	some u in input.users
	_is_active_guest(u)
	u.guest_invited_by != ""
	issue := _sponsor_issue(u.guest_invited_by)
	finding := {
		"app": "slack",
		"subject": u.subject,
		"item": concat("", ["active ", u.guest_kind, " invited by ", issue.who, ": ", issue.reason]),
		"raw": {
			"guest": u.raw,
			"sponsor": issue.sponsor_raw,
			"sponsor_id": u.guest_invited_by,
		},
	}
}
