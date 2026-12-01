# METADATA
# title: Dormant or unrotated service credentials
# description: A non-human service credential (such as an API token or a user-managed service account key)
#   has not been used for more than 90 days or has not been rotated for more than 180 days. Forgotten credentials
#   remain valid targets even when human access is rotated.
# custom:
#   id: dormant_service_credential
#   kind: access_kind
#   short: Dormant service credential
#   updated: '2026-11-28'
#   fix:
#   - Revoke or delete the credential if it is no longer needed.
#   - If it is still needed, rotate it on a schedule or replace it with short-lived workload identity credentials.
package muster.access_kinds.dormant_service_credential

import rego.v1
