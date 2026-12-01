# METADATA
# title: Broad service account impersonation roles in Google Cloud
# description: An IAM policy binding on a Google Cloud organization, folder, or project grants a broad service
#   account impersonation role (Token Creator, Key Admin, or Service Account Admin). Any principal with
#   this binding can impersonate privileged service accounts in that scope and bypass baseline role checks.
# custom:
#   id: gcp_broad_sa_impersonation
#   kind: type
#   short: Broad SA impersonation
#   severity: high
#   step: app_state
#   updated: '2026-11-28'
#   fix:
#   - Scope the impersonation role down to the specific service account resource instead of the project,
#     folder, or organization.
#   - If a broad binding is required, accept the row with a waiver (an owner, a reason, and an end date).
package muster.checks.gcp_broad_sa_impersonation

import rego.v1
