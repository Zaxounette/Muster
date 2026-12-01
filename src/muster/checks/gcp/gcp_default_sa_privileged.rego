# METADATA
# title: Default Google Cloud service accounts with Owner or Editor
# description: 'Users who can launch workloads or actAs in a project inherit project-wide Editor or Owner
#   past their baseline. Root cause: the default Compute Engine or App Engine service account still holds
#   roles/editor or roles/owner.'
# custom:
#   id: gcp_default_sa_privileged
#   kind: type
#   short: Privileged default SA
#   severity: high
#   step: app_state
#   updated: '2026-11-29'
#   fix:
#   - Replace roles/editor or roles/owner on the default service account with least-privilege roles, or
#     disable the default service account.
#   - If a workload still requires it temporarily, accept the row with a waiver (an owner, a reason, and
#     an end date).
package muster.checks.gcp_default_sa_privileged

import rego.v1
