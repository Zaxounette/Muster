# METADATA
# title: Accounts deactivated late after HR end date
# description: Okta deactivated this account more than 4 hours after the end of their last day. Without
#   time-zone-aware deactivation, Okta defaults to UTC, leaving users east of UTC with access for extra
#   hours (SOC 2 CC6.3).
# custom:
#   id: termination_lag
#   kind: type
#   short: Late deactivation
#   severity: medium
#   step: idp_profile
#   updated: '2026-11-30'
#   fix:
#   - Enable time-zone-aware deactivation in the HR app's provisioning settings and ensure every profile
#     has a time zone.
package muster.checks.termination_lag

import rego.v1
