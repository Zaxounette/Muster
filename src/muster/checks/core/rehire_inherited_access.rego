# METADATA
# title: Rehired account inherited pre-exit groups or tokens
# description: A newly created or reactivated identity provider account links to an older app account with
#   the same email that still holds non-baseline groups or pre-rehire tokens.
# custom:
#   id: rehire_inherited_access
#   kind: type
#   short: Rehire inherited pre-exit access
#   severity: high
#   step: app_state
#   group: people
#   updated: '2026-11-28'
#   fix:
#   - Remove non-baseline groups and revoke pre-rehire OAuth tokens on the app account, or reprovision the
#     account cleanly.
package muster.checks.rehire_inherited_access

import rego.v1
