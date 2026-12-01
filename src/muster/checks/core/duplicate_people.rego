# METADATA
# title: Identity provider users with the same name
# description: Two or more active users in the identity provider share the same display name — often a rehired
#   user with a lingering old account, or two distinct users.
# custom:
#   id: duplicate_people
#   kind: type
#   short: Two users with one name
#   severity: low
#   step: idp_profile
#   updated: '2026-11-30'
#   fix:
#   - If it is the same user, deactivate the old account.
#   - If they are different users, accept the issue with a waiver.
package muster.checks.duplicate_people

import rego.v1

_normal_names contains acc.normal_name if {
	some acc in input.accounts
	acc.app == "idp"
	acc.status == "active"
	acc.normal_name != ""
}

_label(acc) := acc.email if {
	acc.email != ""
} else := acc.external_id

deny contains finding if {
	some nname in _normal_names
	found := [acc |
		some acc in input.accounts
		acc.app == "idp"
		acc.status == "active"
		acc.normal_name == nname
	]
	count(found) >= 2
	ids := sort([acc.external_id | some acc in found])
	labels := sort([lbl |
		some acc in found
		lbl := _label(acc)
	])
	first_name := found[0].name
	finding := {
		"app": "idp",
		"subject": concat("", ["name ", first_name]),
		"item": concat("", [format_int(count(found), 10), " active ", input.idp_title, " users: ", concat(", ", labels)]),
		"people": ids,
		"raw": {"name": first_name, "people": ids},
	}
}
