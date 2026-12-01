# METADATA
# title: Gmail mailbox delegates with failing IAM state
# description: A user or group member holds delegate access to a Gmail mailbox, but their identity provider
#   or Workspace account is deactivated, suspended, archived, deleted, or unmanaged.
# custom:
#   id: gmail_delegate_risk
#   kind: type
#   short: Failing mailbox delegate
#   severity: high
#   step: app_state
#   group: people
#   updated: '2026-11-28'
#   fix:
#   - Remove the delegate from the mailbox in Gmail settings, or remove the account from the delegate group
#     in Workspace.
#   - If the account must keep mailbox access, restore and assign it in the identity provider.
package muster.checks.gmail_delegate_risk

import rego.v1
