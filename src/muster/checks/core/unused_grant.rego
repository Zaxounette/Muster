# METADATA
# title: Unused access
# description: This user holds baseline-granted access that has not been used within the configured window
#   (90 days by default), or never since account creation. Unused access increases risk without providing
#   value.
# custom:
#   id: unused_grant
#   kind: type
#   short: Access not used
#   severity: low
#   step: app_state
#   updated: '2026-11-30'
#   fix:
#   - Confirm with the user or their manager whether the access is still needed.
#   - If not, update the baseline condition or grants so the identity provider removes it.
package muster.checks.unused_grant

import rego.v1

_who(g) := g.person_email if {
	g.person_email != ""
} else := g.person_name

deny contains finding if {
	some g in input.grants
	g.lifecycle == "active"
	g.result == "conformant"
	some hop in g.hops
	hop.kind == "usage"
	hop.status == "warn"
	finding := {
		"app": g.app,
		"subject": concat(" · ", [_who(g), g.chain, g.group]),
		"item": concat("", ["in ", g.app_label, ": ", hop.detail]),
		"people": [g.person_id],
		"raw": {
			"grant": g.id,
			"baseline": g.baseline_id,
			"source": hop.evidence,
			"detail": hop.detail,
		},
	}
}
