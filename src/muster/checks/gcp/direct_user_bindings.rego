# METADATA
# title: Direct user bindings in Google Cloud
# description: A user holds a direct IAM binding on a Google Cloud organization, folder, or project instead
#   of inheriting access through a pushed Google group or workforce pool. Direct bindings sit outside the
#   identity provider and are not removed during offboarding.
# custom:
#   id: direct_user_bindings
#   kind: type
#   short: Direct user binding
#   severity: medium
#   step: app_state
#   updated: '2026-11-30'
#   sensitive_permissions:
#   - '*.setIamPolicy'
#   - iam.serviceAccounts.actAs
#   - iam.serviceAccounts.getAccessToken
#   - iam.serviceAccountKeys.create
#   fix:
#   - Add the user to the identity provider group that carries the role, then remove the direct binding.
#   - For break-glass accounts that require a direct binding, accept the issue with a waiver.
package muster.checks.direct_user_bindings

import rego.v1
