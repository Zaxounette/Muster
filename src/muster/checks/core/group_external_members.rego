# METADATA
# title: Baseline groups with external members
# description: External accounts belong to a baseline-granted group and inherit all access the group carries,
#   including cloud permissions.
# custom:
#   id: group_external_members
#   kind: type
#   short: External member
#   severity: medium
#   step: app_state
#   group: rules
#   updated: '2026-11-30'
#   fix:
#   - Remove external accounts from the group, or move external access to a dedicated group.
package muster.checks.group_external_members

import rego.v1
