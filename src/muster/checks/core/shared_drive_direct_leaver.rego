# METADATA
# title: Direct shared drive permissions held by inactive or unmanaged accounts
# description: A deactivated, suspended, archived, or unmanaged user holds direct non-group permissions
#   on a shared drive. Direct permissions bypass group membership controls and persist across department
#   moves and offboarding.
# custom:
#   id: shared_drive_direct_leaver
#   kind: type
#   short: Shared drive direct leaver
#   severity: high
#   step: app_state
#   group: people
#   updated: '2026-11-28'
#   fix:
#   - Remove the direct user permission from the shared drive, and grant shared drive access through baseline-managed
#     groups instead.
package muster.checks.shared_drive_direct_leaver

import rego.v1
