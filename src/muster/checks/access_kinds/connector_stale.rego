# METADATA
# title: No successful read
# description: An integration has not completed a successful read recently. Findings and access state reflect
#   the last completed sync.
# custom:
#   id: connector_stale
#   kind: access_kind
#   updated: '2026-11-30'
#   fix:
#   - Open Integrations, run a test read, and check the vendor status page.
package muster.access_kinds.connector_stale

import rego.v1
