# METADATA
# title: Changed outside the identity provider
# description: Access was modified directly in the app outside the identity provider. The next push may
#   revert the change, or unapproved access may persist.
# custom:
#   id: out-of-band
#   kind: access_kind
#   updated: '2026-11-30'
#   fix:
#   - Apply the intended state in the identity provider, or revert the direct change in the app.
#   - If an identity provider push manages the group, fix the push first so manual additions are not overwritten.
package muster.access_kinds.out_of_band

import rego.v1
