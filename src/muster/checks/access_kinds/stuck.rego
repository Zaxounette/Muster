# METADATA
# title: Access missing
# description: Expected baseline access is still missing after the SLA expired. A chain step failed or a
#   change has not propagated yet.
# custom:
#   id: stuck
#   kind: access_kind
#   updated: '2026-11-30'
#   fix:
#   - Fix the failing step named in the root cause.
#   - If an identity provider push manages the group, fix the push first so manual additions are not overwritten.
package muster.access_kinds.stuck

import rego.v1
