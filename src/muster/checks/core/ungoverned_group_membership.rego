# METADATA
# title: Group memberships outside any baseline
# description: Active users belong to a group that no baseline declares. Groups outside baselines
#   are not governed by lifecycle rules and may retain access across role changes or offboarding.
# custom:
#   id: ungoverned_group_membership
#   kind: type
#   short: Group outside baseline
#   step: app_state
#   group: rules
#   default_enabled: true
#   updated: '2026-12-09'
#   fix:
#   - Add the group to a baseline so lifecycle rules govern its membership.
#   - Or dismiss the line item if this group does not need baseline governance.
package muster.checks.ungoverned_group_membership

import rego.v1
