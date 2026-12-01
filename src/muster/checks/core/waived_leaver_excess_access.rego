# METADATA
# title: Waived leavers keeping groups, admin roles, or OAuth tokens
# description: A leaver's active app account is waived for mail continuity, but the account still holds
#   group memberships, admin roles, or active OAuth tokens.
# custom:
#   id: waived_leaver_excess_access
#   kind: type
#   short: Waived leaver excess access
#   severity: high
#   step: app_state
#   group: people
#   updated: '2026-11-28'
#   fix:
#   - Remove group memberships, admin roles, and OAuth tokens from the waived leaver account while keeping
#     only mailbox access.
package muster.checks.waived_leaver_excess_access

import rego.v1
