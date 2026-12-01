# METADATA
# title: Push failure
# description: The identity provider is failing to push a group (or part of it) to the app, leaving group
#   members without access. A single invalid member can block the entire group push, and missed updates
#   are not automatically retried after toggling push off and on.
# custom:
#   id: systemic
#   kind: access_kind
#   updated: '2026-11-30'
#   fix:
#   - Open the group push status in the identity provider and resolve the reported error.
#   - Re-push the group.
package muster.access_kinds.systemic

import rego.v1
