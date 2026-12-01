# METADATA
# title: Storage HMAC keys older than rotation limit or owned by leavers
# description: An active Google Cloud Storage HMAC key is older than the rotation limit or belongs to an
#   inactive or departed user. HMAC keys are long-lived static credentials that do not appear in service
#   account key listings.
# custom:
#   id: gcp_hmac_key_leaver_or_aged
#   kind: type
#   short: Aged or leaver GCS HMAC key
#   severity: high
#   step: app_state
#   updated: '2026-11-29'
#   fix:
#   - Deactivate and delete the unused or aged HMAC key in Cloud Storage settings, and migrate workloads
#     to short-lived credentials.
package muster.checks.gcp_hmac_key_leaver_or_aged

import rego.v1
