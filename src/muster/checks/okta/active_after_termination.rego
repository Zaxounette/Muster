# METADATA
# title: Accounts still active after HR end date
# description: The HR end date on this Okta profile is more than 4 hours in the past, yet the account remains
#   active and retains all access. Checks read the end date attribute (terminationDate by default) and profile
#   time zone.
# custom:
#   id: active_after_termination
#   kind: type
#   short: Active after end date
#   severity: high
#   step: idp_profile
#   updated: '2026-11-30'
#   fix:
#   - Verify the HR record and confirm the import reached Okta, or deactivate the account in Okta.
package muster.checks.active_after_termination

import rego.v1
