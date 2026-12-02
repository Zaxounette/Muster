# METADATA
# title: Admin roles that the integration cannot read
# description: The integration cannot read which accounts hold admin roles. Until resolved, admin checks
#   report no admins for this tool and unwaived admins remain hidden.
# custom:
#   id: admin_role_not_read
#   kind: type
#   short: Admin roles not read
#   severity: medium
#   step: app_state
#   updated: '2026-11-30'
#   fix:
#   - Grant the integration read-only permission to list admin roles in your integration settings.
#   - Run a test read in Integrations. This issue closes after the next full sync that reads admin roles.
package muster.checks.admin_role_not_read

import rego.v1
