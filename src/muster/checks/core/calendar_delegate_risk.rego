# METADATA
# title: Calendar delegates with failing identity state
# description: A user or group member holds owner or writer delegate access to a calendar, but their identity
#   provider or app account is deactivated, suspended, archived, deleted, or unmanaged.
# custom:
#   id: calendar_delegate_risk
#   kind: type
#   short: Failing calendar delegate
#   severity: high
#   step: app_state
#   group: people
#   updated: '2026-11-28'
#   fix:
#   - Remove the delegate from the calendar access list, or remove the account from the delegate group.
#   - If the account must keep calendar access, restore and assign it in the identity provider.
package muster.checks.calendar_delegate_risk

import rego.v1
