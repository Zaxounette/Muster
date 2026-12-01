# METADATA
# title: Admin accounts without an approved exception
# description: Access rules cannot grant admin roles, so every admin sits outside baselines and requires
#   an approved waiver (owner, reason, and expiry). Direct admin role assignments carry elevated risk when
#   group-based admin roles are supported.
# custom:
#   id: admin_role
#   kind: type
#   short: Admin without exception
#   severity: medium
#   step: app_state
#   updated: '2026-11-30'
#   fix:
#   - If the user requires the role, accept the issue with a waiver (owner, reason, ticket, and end date).
#   - Otherwise, remove the admin role in the app or identity provider.
package muster.checks.admin_role

import rego.v1

_who(acc) := acc.email if {
	acc.email != ""
} else := acc.external_id

_people(acc, accounts) := [acc.external_id] if {
	acc.app == "idp"
} else := [u.external_id |
	some u in accounts
	u.app == "idp"
	u.email_key != ""
	u.email_key == acc.email_key
]

_base_item(acc) := concat("", [acc.privilege, " in ", acc.app_label])

_with_path(acc) := concat("", [_base_item(acc), " — ", acc.admin_assignment]) if {
	acc.admin_assignment != ""
} else := _base_item(acc)

_admin_item(acc) := concat("", [_with_path(acc), " (assigned by ", acc.admin_assigned_by, ")"]) if {
	acc.admin_assigned_by != ""
} else := _with_path(acc)

_severity(acc) := "high" if {
	acc.admin_direct
} else := "low" if {
	acc.admin_group_unsupported
} else := ""

_raw_base(acc) := {"app": acc.app, "id": acc.external_id, "email": acc.raw_email, "privilege": acc.privilege}

_raw_with_path(acc) := object.union(_raw_base(acc), {"assignment_path": acc.admin_assignment}) if {
	acc.admin_assignment != ""
} else := _raw_base(acc)

_admin_raw(acc) := object.union(_raw_with_path(acc), {"assigned_by": acc.admin_assigned_by}) if {
	acc.admin_assigned_by != ""
} else := _raw_with_path(acc)

deny contains finding if {
	some acc in input.accounts
	acc.status == "active"
	acc.privilege != ""
	who := _who(acc)
	finding := {
		"app": acc.app,
		"subject": concat("", [acc.app, " ", who]),
		"item": _admin_item(acc),
		"people": _people(acc, input.accounts),
		"shown": who,
		"severity": _severity(acc),
		"raw": _admin_raw(acc),
	}
}
