# METADATA
# title: Active movers with individual app assignments
# description: An active mover holds an individual app assignment instead of a group-based assignment, so
#   department or role changes do not remove the app automatically.
# custom:
#   id: direct_app_assignment
#   kind: type
#   short: Direct app assignment
#   severity: medium
#   step: idp_group
#   group: rules
#   updated: '2026-11-28'
#   fix:
#   - Replace the individual app assignment with a group-based assignment in the identity provider.
package muster.checks.direct_app_assignment

import rego.v1
