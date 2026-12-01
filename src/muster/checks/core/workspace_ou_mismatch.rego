# METADATA
# title: App users in an unexpected organizational unit
# description: An active app user is in an organizational unit that does not match the baseline's expected
#   organizational unit. Services or policies tied to the expected unit may be off.
# custom:
#   id: workspace_ou_mismatch
#   kind: type
#   short: Wrong organizational unit
#   severity: medium
#   step: app_state
#   group: people
#   updated: '2026-11-28'
#   fix:
#   - Move the user to the expected organizational unit in the app directory, or update the baseline target.
package muster.checks.workspace_ou_mismatch

import rego.v1
