# METADATA
# title: Active accounts holding unapproved wide-scope OAuth grants
# description: An active account holds an OAuth token grant with wide mail, drive, or directory admin scopes
#   for an external client ID that is not on the approved allowlist. Token grants persist across password
#   resets.
# custom:
#   id: unapproved_wide_oauth_grant
#   kind: type
#   short: Unapproved wide OAuth grant
#   severity: high
#   step: app_state
#   group: apps
#   updated: '2026-11-28'
#   fix:
#   - Revoke the unapproved OAuth token grant in the app admin console if it is not authorized.
#   - If the third-party client is approved, add its client ID to the allowlist or accept the row with a
#     waiver.
package muster.checks.unapproved_wide_oauth_grant

import rego.v1
