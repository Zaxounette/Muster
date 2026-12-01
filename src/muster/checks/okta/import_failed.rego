# METADATA
# title: Failed HR imports
# description: The latest HR import failed. Okta retains stale profile data, preventing new hires, movers,
#   and leavers from propagating.
# custom:
#   id: import_failed
#   kind: type
#   short: Import failed
#   severity: high
#   step: idp_profile
#   updated: '2026-11-30'
#   fix:
#   - Inspect the import error in the Okta System Log.
#   - Fix the underlying cause (credentials or field mappings) and re-run the import.
package muster.checks.import_failed

import rego.v1
