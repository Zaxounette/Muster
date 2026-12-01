# METADATA
# title: Stale HR imports
# description: The last successful HR import is over 48 hours old, or an import has been running for over
#   6 hours without completing. Checks are evaluating against stale HR data (apps with no imports in 7 days
#   are skipped).
# custom:
#   id: import_stale
#   kind: type
#   short: Import stale
#   severity: medium
#   step: idp_profile
#   updated: '2026-11-30'
#   fix:
#   - Check the app's import schedule and recent runs in Okta, then trigger a new import.
package muster.checks.import_stale

import rego.v1
