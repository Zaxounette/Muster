# METADATA
# title: BigQuery dataset ACL risks in Google Cloud
# description: A BigQuery dataset access list grants access directly to a user, to allAuthenticatedUsers,
#   or through a group containing an inactive, leaver, or external member. Dataset ACLs sit outside project-level
#   IAM policies.
# custom:
#   id: gcp_bigquery_dataset_iam_risk
#   kind: type
#   short: BigQuery dataset ACL risk
#   severity: high
#   step: app_state
#   updated: '2026-11-29'
#   fix:
#   - Remove direct user entries, allAuthenticatedUsers, or inactive group members from the BigQuery dataset
#     access list or Google group.
#   - Grant dataset access through a managed baseline group, or accept an approved exception with a waiver.
package muster.checks.gcp_bigquery_dataset_iam_risk

import rego.v1
