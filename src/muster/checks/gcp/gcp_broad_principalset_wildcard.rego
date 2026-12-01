# METADATA
# title: Wildcard principalSet bindings in Google Cloud
# description: An IAM policy binding grants a role to a principalSet://.../* wildcard, allowing every identity
#   in the federation pool to reach this Google Cloud role and bypassing group-scoped baselines.
# custom:
#   id: gcp_broad_principalset_wildcard
#   kind: type
#   short: Wildcard principalSet binding
#   severity: high
#   step: app_state
#   updated: '2026-11-29'
#   fix:
#   - Replace the trailing /* wildcard with a specific group or subject principalSet://... path.
#   - If pool-wide access is required, accept the row with a waiver (an owner, a reason, and an end date).
package muster.checks.gcp_broad_principalset_wildcard

import rego.v1
