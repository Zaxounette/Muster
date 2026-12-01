# METADATA
# title: Okta API tokens whose creator is inactive or missing
# description: An active Okta SSWS API token is bound to a user account that is suspended, deprovisioned,
#   or missing. If the creator is suspended, the token keeps its admin privileges; if deactivated, integrations
#   using it break.
# custom:
#   id: orphaned_api_token
#   kind: type
#   short: Orphaned API token
#   severity: high
#   step: idp_profile
#   group: apps
#   updated: '2026-11-28'
#   fix:
#   - Revoke the API token in Okta under Security, API, Tokens.
#   - Replace any active integration with an OAuth 2.0 service app using read-only scopes.
package muster.checks.orphaned_api_token

import rego.v1
