# METADATA
# title: Old access
# description: A user changed roles, but access from their previous baseline remains in the app.
# custom:
#   id: stale_access
#   kind: access_kind
#   updated: '2026-11-30'
#   fix:
#   - Remove the stale access in the app.
#   - If the user still needs it, add it to their new baseline or accept it with a waiver.
package muster.access_kinds.stale_access

import rego.v1
