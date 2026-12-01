# METADATA
# title: External-domain principals in Google Cloud IAM
# description: An IAM policy binding on a Google Cloud organization, folder, or project includes a user,
#   group, or service account outside the organization's domain. External principals sit outside the identity
#   provider and are not removed when employees leave.
# custom:
#   id: gcp_external_iam_principal
#   kind: type
#   short: External IAM principal
#   severity: high
#   step: app_state
#   updated: '2026-11-28'
#   fix:
#   - Remove the external principal from the IAM policy binding, or move access into an approved internal
#     group.
#   - If external access is required for a partner, accept the row with a waiver (an owner, a reason, and
#     an end date).
package muster.checks.gcp_external_iam_principal

import rego.v1
