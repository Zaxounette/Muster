# METADATA
# title: Baseline groups allowing member additions outside push
# description: Group owners or members can add users directly in the app. Anyone added this way receives
#   the group's access (including cloud roles) outside the identity provider.
# custom:
#   id: group_who_can_add
#   kind: type
#   short: Members added past push
#   severity: medium
#   step: app_state
#   group: rules
#   updated: '2026-11-30'
#   fix:
#   - Restrict member additions to managers and keep membership managed by identity provider push.
package muster.checks.group_who_can_add

import rego.v1
