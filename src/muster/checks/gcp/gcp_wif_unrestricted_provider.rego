# METADATA
# title: Federated identity pool providers with empty attributeCondition
# description: Muster cannot prove a federated Google Cloud role is limited to baseline users (or removed
#   when a user moves or leaves) because the Workforce or Workload Identity Pool provider has an empty attributeCondition,
#   allowing any subject from the issuer to exchange a token into the binding.
# custom:
#   id: gcp_wif_unrestricted_provider
#   kind: type
#   short: Empty WIF attributeCondition
#   severity: high
#   step: app_state
#   updated: '2026-11-28'
#   fix:
#   - Set a strict CEL attributeCondition on the identity pool provider restricting token exchange to authorized
#     subjects or groups, then re-run verification.
package muster.checks.gcp_wif_unrestricted_provider

import rego.v1

deny contains finding if {
	some p in input.wif_providers
	p.state == "ACTIVE"
	not p.disabled
	trim_space(p.attribute_condition) == ""
	finding := {
		"app": "gcp",
		"subject": concat("", [p.provider_name, " (", p.pool_kind, " pool ", p.pool_id, ")"]),
		"severity": "high",
		"item": concat("", ["Muster cannot prove this federated GCP role is limited to baseline users — root cause: empty attributeCondition on ", p.pool_kind, " pool ", p.pool_id, " provider ", p.provider_id]),
		"raw": p.raw,
	}
}
