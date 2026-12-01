# METADATA
# title: HR imports halted by an import safeguard
# description: 'Okta halts an HR import when too many users would be unassigned (over 20% by default). Until
#   an admin confirms or cancels it, HR updates are blocked: new hires miss access and leavers retain it.'
# custom:
#   id: import_safeguard_stop
#   kind: type
#   short: Import stopped
#   severity: high
#   step: idp_profile
#   updated: '2026-11-30'
#   fix:
#   - Review the pending unassignments on the app's Import tab in Okta.
#   - Confirm the import if the changes are expected, or cancel it and fix the HR data.
package muster.checks.import_safeguard_stop

import rego.v1
