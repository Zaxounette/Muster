# METADATA
# title: Spreadsheet permissions held by inactive or unmanaged accounts
# description: A deactivated, suspended, archived, or unmanaged account holds direct or group-based permissions
#   on a spreadsheet. Direct and unmonitored group shares persist across department moves and offboarding.
# custom:
#   id: workspace_sheet_iam_risk
#   kind: type
#   short: Sheet access risk
#   severity: high
#   step: app_state
#   group: people
#   updated: '2026-11-29'
#   fix:
#   - Remove the direct user or group permission from the spreadsheet, and manage access through baseline-governed
#     groups instead.
package muster.checks.workspace_sheet_iam_risk

import rego.v1
