# METADATA
# title: Admin waivers still active after a role or department change
# description: An active admin role waiver was granted before the user's department, title, or organizational
#   unit changed. The waiver may no longer match their current role.
# custom:
#   id: admin_waiver_stale_after_move
#   kind: type
#   short: Stale admin waiver
#   severity: high
#   step: idp_profile
#   group: people
#   updated: '2026-11-28'
#   fix:
#   - Review the user's current role and revoke the admin waiver if they no longer need admin access.
package muster.checks.admin_waiver_stale_after_move

import rego.v1
