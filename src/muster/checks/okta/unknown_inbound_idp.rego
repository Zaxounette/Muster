# METADATA
# title: Inbound identity providers without an approved exception
# description: An active inbound identity provider (SAML, OIDC, or Org2Org) is configured in Okta without
#   an approved exception. Unapproved inbound providers can let external accounts sign in as internal users
#   and bypass baseline and group checks.
# custom:
#   id: unknown_inbound_idp
#   kind: type
#   short: Unknown inbound provider
#   severity: high
#   step: idp_profile
#   group: people
#   updated: '2026-11-30'
#   fix:
#   - If this inbound identity provider is expected, accept the issue with a waiver (owner, reason, and
#     end date).
#   - Otherwise, deactivate and delete it in Okta under Security -> Identity Providers.
package muster.checks.unknown_inbound_idp

import rego.v1
