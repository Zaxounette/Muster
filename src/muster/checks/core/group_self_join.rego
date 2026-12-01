# METADATA
# title: Baseline groups that people can join without approval
# description: Group membership can grow outside the identity provider. Anyone who joins inherits the access
#   carried by the group, including cloud roles.
# custom:
#   id: group_self_join
#   kind: type
#   short: Group open to join
#   severity: medium
#   step: app_state
#   group: rules
#   updated: '2026-11-30'
#   fix:
#   - Restrict group membership to invited users only.
package muster.checks.group_self_join

import rego.v1
