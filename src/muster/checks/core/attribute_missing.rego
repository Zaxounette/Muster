# METADATA
# title: Users missing an attribute read by a baseline
# description: A baseline rule reads an attribute that is unset for this user in the identity provider,
#   preventing them from matching the rule and receiving birthright access.
# custom:
#   id: attribute_missing
#   kind: type
#   short: Attribute without a value
#   severity: medium
#   step: idp_profile
#   updated: '2026-11-30'
#   fix:
#   - Populate the attribute in the identity provider or HR system.
#   - If the user should not receive the access, accept the issue with a waiver.
package muster.checks.attribute_missing

import rego.v1

_is_missing(attrs, name) if {
	not name in object.keys(attrs)
}

_is_missing(attrs, name) if {
	attrs[name] == null
}

_is_missing(attrs, name) if {
	is_string(attrs[name])
	trim_space(attrs[name]) == ""
}

deny contains finding if {
	some attr in input.baseline_attributes
	lacking := sort([u.id |
		some u in input.active_users
		u.status == "active"
		_is_missing(u.attributes, attr.name)
	])
	count(lacking) > 0
	finding := {
		"app": "idp",
		"subject": concat("", ["attribute ", attr.name]),
		"item": concat("", ["no ", attr.name, " (read by ", concat(", ", attr.baselines), ")"]),
		"people": lacking,
		"raw": {
			"attribute": attr.name,
			"baselines": attr.baselines,
			"people": count(lacking),
		},
	}
}
