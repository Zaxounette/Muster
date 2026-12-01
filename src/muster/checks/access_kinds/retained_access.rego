# METADATA
# title: Access after the exit
# description: A departed user still holds active access in an app after the leaver SLA, including membership
#   in groups carrying cloud bindings. When an app is not provisioned by the identity provider, offboarding
#   will not remove the account automatically.
# custom:
#   id: retained_access
#   kind: access_kind
#   updated: '2026-11-30'
#   fix:
#   - Deactivate the account or remove its access directly in the app.
#   - Investigate why offboarding missed it (for example, an unprovisioned app).
package muster.access_kinds.retained_access

import rego.v1
