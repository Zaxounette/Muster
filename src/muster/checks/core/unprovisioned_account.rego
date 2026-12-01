# METADATA
# title: App accounts that the identity provider did not provision
# description: An active app account belongs to an active identity provider user, but that user has no assignment
#   to the app in the identity provider. Someone created the account directly in the app, so deprovisioning
#   in the identity provider does not remove it.
# custom:
#   id: unprovisioned_account
#   kind: type
#   short: Not provisioned by IdP
#   severity: medium
#   step: app_state
#   group: people
#   updated: '2026-11-25'
#   fix:
#   - Assign the user to the app in the identity provider so it links and manages the account, or remove
#     the account from the app.
#   - If the account must stay unmanaged, accept the row with a waiver.
package muster.checks.unprovisioned_account

import rego.v1
