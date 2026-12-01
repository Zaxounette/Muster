# METADATA
# title: Custom Google Cloud roles with escalation permissions
# description: A bound custom role in Google Cloud includes sensitive IAM-escalation permissions (such as
#   setIamPolicy, serviceAccounts.actAs, getAccessToken, serviceAccountKeys.create, or cloudbuild.builds.create)
#   that allow users to escalate past their baseline.
# custom:
#   id: gcp_custom_role_escalation
#   kind: type
#   short: Custom role escalation
#   severity: high
#   step: app_state
#   updated: '2026-11-29'
#   fix:
#   - Remove the escalation permissions from the custom role, or restrict the binding to an approved group.
#   - If the permissions are required, accept the row with a waiver (an owner, a reason, and an end date).
package muster.checks.gcp_custom_role_escalation

import rego.v1
