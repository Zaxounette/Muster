# METADATA
# title: Active baseline users without an app license
# description: An active user covered by a baseline has no paid app license assigned, so they cannot use
#   the app's services despite holding group access.
# custom:
#   id: workspace_license_missing
#   kind: type
#   short: Missing app license
#   severity: high
#   step: app_state
#   group: people
#   updated: '2026-11-28'
#   fix:
#   - Assign the required app license to the user, or check automatic licensing rules.
package muster.checks.workspace_license_missing

import rego.v1
