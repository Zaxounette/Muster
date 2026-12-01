# METADATA
# title: Suspended accounts that still hold a paid app license
# description: A suspended or archived account still holds a paid app license seat. Reclaiming the seat
#   frees licensing cost and ensures no paid services remain attached.
# custom:
#   id: suspended_holds_license
#   kind: type
#   short: Suspended holds license
#   severity: low
#   step: app_state
#   group: people
#   updated: '2026-11-28'
#   fix:
#   - Unassign the paid license from the suspended account.
package muster.checks.suspended_holds_license

import rego.v1
