# METADATA
# title: Cloud Storage bucket IAM bindings outside baseline access
# description: A Google Cloud Storage bucket IAM policy grants direct user access, public allUsers or allAuthenticatedUsers
#   access, domain-wide access, or access via a group containing an inactive or unmanaged member.
# custom:
#   id: gcp_bucket_iam_risk
#   kind: type
#   short: GCS bucket IAM risk
#   severity: high
#   step: app_state
#   updated: '2026-11-29'
#   fix:
#   - Remove direct user, public, or domain-wide bindings from the bucket IAM policy and grant access only
#     through baseline-managed groups.
package muster.checks.gcp_bucket_iam_risk

import rego.v1
