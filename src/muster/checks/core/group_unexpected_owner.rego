# METADATA
# title: Baseline groups with unexpected owners or managers
# description: A user holds the OWNER or MANAGER role on a baseline-managed app group outside the identity
#   provider push account. Group owners and managers can add or remove members directly in the app, bypassing
#   identity provider rules and lifecycle controls.
# custom:
#   id: group_unexpected_owner
#   kind: type
#   short: Unexpected group owner or manager
#   severity: medium
#   step: app_state
#   group: rules
#   updated: '2026-11-28'
#   fix:
#   - Demote unexpected owners and managers to MEMBER in the app, leaving only the identity provider push
#     account as manager.
package muster.checks.group_unexpected_owner

import rego.v1
