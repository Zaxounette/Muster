# METADATA
# title: Suspended Okta accounts with active app access or past end date
# description: The Okta account is Suspended, but a downstream app account is still active or the HR end
#   date is more than 4 hours in the past. Suspending in Okta does not deactivate downstream apps such as
#   Google Workspace.
# custom:
#   id: suspended_split_brain
#   kind: type
#   short: Suspended split-brain
#   severity: high
#   step: app_state
#   group: people
#   updated: '2026-11-28'
#   fix:
#   - Deactivate the user in Okta if they left, and remove or suspend active downstream app accounts.
package muster.checks.suspended_split_brain

import rego.v1
