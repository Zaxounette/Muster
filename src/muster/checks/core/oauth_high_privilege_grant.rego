# METADATA
# title: High-privilege OAuth or delegation grants without an active owner
# description: An OAuth token grant or delegation client holds wide admin, mail, drive, or cloud scopes,
#   and its account or authorizing owner is suspended, departed, or not managed by the identity provider.
# custom:
#   id: oauth_high_privilege_grant
#   kind: type
#   short: Wide OAuth or DWD grant
#   severity: high
#   step: app_state
#   group: apps
#   updated: '2026-11-28'
#   fix:
#   - Review the client id and scopes in the app admin console and remove unused or orphaned grants.
#   - If a service integration needs the grant, assign an active owner and accept the row with a waiver.
package muster.checks.oauth_high_privilege_grant

import rego.v1
