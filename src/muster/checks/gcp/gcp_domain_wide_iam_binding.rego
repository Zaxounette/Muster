# METADATA
# title: Domain-wide IAM bindings in Google Cloud
# description: An IAM policy binding on a Google Cloud organization, folder, or project grants a role to
#   domain:*. Every account in the domain (including contractors, movers, bots, and fallback accounts) can
#   reach this role outside baselines.
# custom:
#   id: gcp_domain_wide_iam_binding
#   kind: type
#   short: Domain-wide IAM binding
#   severity: high
#   step: app_state
#   updated: '2026-11-29'
#   fix:
#   - '{''Replace the domain'': ''member with a Google group managed by the identity provider.''}'
#   - If domain-wide access is required, accept the row with a waiver (an owner, a reason, and an end date).
package muster.checks.gcp_domain_wide_iam_binding

import rego.v1
