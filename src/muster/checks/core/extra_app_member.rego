# METADATA
# title: App members added outside the identity provider
# description: A user holds access directly in the app (group, user group, or role binding) without a matching
#   baseline or identity provider group. Because it was added outside the identity provider, role changes
#   and offboarding will not remove it.
# custom:
#   id: extra_app_member
#   kind: type
#   short: Added in the app
#   severity: medium
#   step: app_state
#   updated: '2026-11-30'
#   fix:
#   - Remove the user from the group or role in the app.
#   - If access is required, add it to a baseline or identity provider group so provisioning manages it.
package muster.checks.extra_app_member

import rego.v1
