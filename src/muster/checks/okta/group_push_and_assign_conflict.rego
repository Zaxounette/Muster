# METADATA
# title: Groups used for both App Assignment and Group Push
# description: An Okta group is both assigned to an app and pushed to that same app via Group Push. Okta
#   does not support using the same group for both, which silently breaks group push and app assignment
#   updates.
# custom:
#   id: group_push_and_assign_conflict
#   kind: type
#   short: Dual-use push and assign group
#   severity: high
#   step: push
#   updated: '2026-11-28'
#   fix:
#   - Use one group for App Assignment and a separate group for Group Push.
package muster.checks.group_push_and_assign_conflict

import rego.v1
