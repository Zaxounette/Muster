# METADATA
# title: Service account resource-level IAM risks in Google Cloud
# description: A Google Cloud service account's own resource IAM policy grants serviceAccountTokenCreator,
#   serviceAccountUser, or workloadIdentityUser directly to a user or through a group containing an inactive,
#   leaver, or external member. Resource-level service account bindings are invisible to project-level IAM
#   checks.
# custom:
#   id: gcp_sa_resource_iam_risk
#   kind: type
#   short: SA resource IAM risk
#   severity: high
#   step: app_state
#   updated: '2026-11-29'
#   fix:
#   - Remove the direct user or inactive group member from the service account IAM policy or the Google
#     group.
#   - If access is required, grant it through a managed baseline group and accept any exception with a waiver.
package muster.checks.gcp_sa_resource_iam_risk

import rego.v1
