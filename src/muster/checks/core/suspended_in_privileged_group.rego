# METADATA
# title: Suspended accounts still in privileged groups
# description: A suspended app account is still a member of a baseline group that carries app or cloud access.
#   Unsuspending the account restores that access immediately.
# custom:
#   id: suspended_in_privileged_group
#   kind: type
#   short: Suspended in privileged group
#   severity: high
#   step: app_state
#   group: rules
#   updated: '2026-11-28'
#   fix:
#   - Remove the suspended account from the baseline group in the identity provider or app.
package muster.checks.suspended_in_privileged_group

import rego.v1
