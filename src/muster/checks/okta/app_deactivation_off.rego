# METADATA
# title: Apps where Okta does not deactivate users
# description: Okta provisions users to this app, but Deactivate Users is disabled. When a user leaves and
#   is deactivated in Okta, their app account remains active until removed manually. Applies to Google Workspace,
#   Microsoft 365, Slack, Zoom, Zscaler, and Okta org-to-org apps.
# custom:
#   id: app_deactivation_off
#   kind: type
#   short: Deactivation off
#   severity: high
#   step: app_state
#   updated: '2026-12-01'
#   fix:
#   - Enable Deactivate Users under Provisioning -> To App in Okta, then remove any lingering accounts for
#     departed users.
package muster.checks.app_deactivation_off

import rego.v1

deny contains finding if {
	some app in input.apps
	app.provisioning_enabled
	not app.deactivate_enabled
	finding := {
		"app": "idp",
		"subject": concat("", ["app ", app.label]),
		"item": "Okta provisions users to the app, but Deactivate Users is off",
		"raw": {
			"app": {
				"id": app.id,
				"name": app.name,
				"label": app.label,
			},
			"feature": app.feature_raw,
		},
	}
}
