# METADATA
# title: Deleted IAM tombstones in Google Cloud
# description: 'A Google Cloud organization, folder, or project IAM policy binding still contains a deleted:user:
#   or deleted:serviceAccount: tombstone entry left after account deletion.'
# custom:
#   id: gcp_deleted_iam_tombstone
#   kind: type
#   short: Deleted IAM tombstone
#   severity: low
#   step: app_state
#   updated: '2026-11-28'
#   fix:
#   - Remove the deleted member entry from the IAM policy binding to keep policies clean and avoid confusion.
package muster.checks.gcp_deleted_iam_tombstone

import rego.v1
