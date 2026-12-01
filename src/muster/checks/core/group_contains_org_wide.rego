# METADATA
# title: Baseline groups containing all-users org-wide member
# description: A baseline-managed app group contains an all-users-in-domain (CUSTOMER) member directly or
#   through a nested group. Every user, contractor, and service account in the domain receives the access
#   that the group carries.
# custom:
#   id: group_contains_org_wide
#   kind: type
#   short: Group includes all domain users
#   severity: high
#   step: app_state
#   group: rules
#   updated: '2026-11-28'
#   fix:
#   - Remove the all-users-in-domain member from the group or nested group, and grant access only through
#     explicit baseline-managed groups.
package muster.checks.group_contains_org_wide

import rego.v1

deny contains finding if {
	some g in input.groups
	some cm in g.customer_members
	finding := {
		"subject": g.key,
		"item": concat("", ["contains all-users CUSTOMER member", cm.via, g.bound]),
		"severity": "high",
		"app": "workspace",
		"raw": {"group": g.key, "path": cm.path, "member": cm.member},
	}
}
