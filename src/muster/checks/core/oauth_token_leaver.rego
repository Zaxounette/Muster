# METADATA
# title: Active OAuth tokens on accounts that left
# description: An account that is suspended, archived, or no longer active in the identity provider still
#   holds active OAuth token grants. If the account is restored, or if a token stays valid, third-party
#   apps can keep access to app data.
# custom:
#   id: oauth_token_leaver
#   kind: type
#   short: OAuth token on leaver
#   severity: high
#   step: app_state
#   group: apps
#   updated: '2026-11-28'
#   fix:
#   - Revoke the active OAuth token grants for the account in the app admin console.
#   - Delete or confirm suspension of the account if the person left.
package muster.checks.oauth_token_leaver

import rego.v1
