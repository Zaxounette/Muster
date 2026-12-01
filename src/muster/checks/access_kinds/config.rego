# METADATA
# title: Configuration
# description: A configuration step in the chain is not granting as declared (for example, an inactive rule,
#   a renamed group in a cloud binding, or a manually managed group drifting out of sync).
# custom:
#   id: config
#   kind: access_kind
#   updated: '2026-11-30'
#   fix:
#   - Update the misconfigured step named in the root cause.
#   - Attach manually managed groups to a push or rule so membership stays in sync.
package muster.access_kinds.config

import rego.v1
