# METADATA
# title: Groups that carry cloud access and allow external members
# description: Any external account added to this group inherits the cloud access bound to it.
# custom:
#   id: group_allows_external
#   kind: type
#   short: Cloud group allows outsiders
#   severity: medium
#   step: app_state
#   group: rules
#   updated: '2026-11-30'
#   fix:
#   - Disable external membership for the group.
package muster.checks.group_allows_external

import rego.v1

deny contains finding if {
	some g in input.groups
	g.settings != null
	g.in_cloud == true
	g.allows_external == true
	finding := {
		"subject": g.key,
		"item": "allows members outside the domain · has a Google Cloud binding",
		"app": "workspace",
		"raw": g.settings,
	}
}
