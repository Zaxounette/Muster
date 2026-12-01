# METADATA
# title: New hires stuck in Staged or Provisioned past hire date
# description: This Okta account remains Staged or Provisioned more than 4 hours past its hire date, blocking
#   sign-in and baseline access.
# custom:
#   id: joiner_stuck_staged
#   kind: type
#   short: Stuck in Staged
#   severity: medium
#   step: idp_profile
#   group: people
#   updated: '2026-11-30'
#   fix:
#   - Activate the account in Okta, or confirm whether onboarding was delayed.
package muster.checks.joiner_stuck_staged

import rego.v1
