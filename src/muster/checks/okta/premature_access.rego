# METADATA
# title: Accounts active before hire date
# description: The Okta account is active while its hire date is still in the future. The user can sign
#   in and receive baseline access before their start date.
# custom:
#   id: premature_access
#   kind: type
#   short: Active before hire date
#   severity: high
#   step: idp_profile
#   group: people
#   updated: '2026-11-28'
#   fix:
#   - Move the account back to Staged or Suspended until the hire date, or correct the hire date attribute.
package muster.checks.premature_access

import rego.v1
