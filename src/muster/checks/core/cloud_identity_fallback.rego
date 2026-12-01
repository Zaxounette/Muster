# METADATA
# title: App accounts still active after identity provider offboarding
# description: An account is active in the app while not active in the identity provider. Removing a paid
#   license without suspending the user leaves an active cloud identity that retains cloud, group, and SSO
#   access.
# custom:
#   id: cloud_identity_fallback
#   kind: type
#   short: Active app after offboarding
#   severity: high
#   step: app_state
#   group: people
#   updated: '2026-11-28'
#   fix:
#   - Suspend or delete the app account instead of only removing its license.
package muster.checks.cloud_identity_fallback

import rego.v1

deny contains finding if {
	input.has_active_emails == true
	some u in input.users
	not u.inactive
	not u.email in input.active_emails
	finding := {
		"subject": u.email,
		"item": "active in Workspace while not active in Okta (retains Cloud Identity / GCP / Group access)",
		"severity": "high",
		"app": "workspace",
		"raw": u.raw,
	}
}
