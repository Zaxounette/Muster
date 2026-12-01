# METADATA
# title: Account not in the identity provider
# description: An active app account has no matching user in the identity provider. No baseline governs
#   it, so offboarding will not remove it.
# custom:
#   id: unmanaged_account
#   kind: access_kind
#   updated: '2026-11-30'
#   fix:
#   - Remove the account from the app, or onboard the user in the identity provider.
#   - For intentional service or shared accounts, accept the issue with a waiver.
package muster.access_kinds.unmanaged_account

import rego.v1
