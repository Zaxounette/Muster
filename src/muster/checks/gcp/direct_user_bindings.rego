# METADATA
# title: Direct user bindings in Google Cloud
# description: A user holds a direct IAM binding on a Google Cloud organization, folder, or project instead
#   of inheriting access through a pushed Google group or workforce pool. Direct bindings sit outside the
#   identity provider and are not removed during offboarding.
# custom:
#   id: direct_user_bindings
#   kind: type
#   short: Direct user binding
#   severity: medium
#   step: app_state
#   updated: '2026-11-30'
#   sensitive_permissions:
#   - '*.setIamPolicy'
#   - iam.serviceAccounts.actAs
#   - iam.serviceAccounts.getAccessToken
#   - iam.serviceAccountKeys.create
#   fix:
#   - Add the user to the identity provider group that carries the role, then remove the direct binding.
#   - For break-glass accounts that require a direct binding, accept the issue with a waiver.
package muster.checks.direct_user_bindings

import rego.v1

_by_suffix(b) := concat("", [" · added by ", b.actor]) if {
	b.actor != ""
} else := ""

_finding_base(b) := {
	"app": "gcp",
	"subject": concat("", [b.email, " · ", b.role, " on ", b.scope]),
	"item": concat("", ["role ", b.role, " on ", b.scope, b.cond_suffix, _by_suffix(b)]),
	"raw": b.direct_raw,
}

_with_severity(b) := object.union(_finding_base(b), {"severity": "high"}) if {
	b.sensitive
} else := _finding_base(b)

deny contains finding if {
	some b in input.iam_bindings
	not b.early_handled
	startswith(b.member, "user:")
	b.email != ""
	not b.skip_d2
	finding := _with_severity(b)
}
