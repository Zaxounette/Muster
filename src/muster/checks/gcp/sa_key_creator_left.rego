# METADATA
# title: Service account keys created by departed users
# description: A user-managed service account key is still active, but its creator is no longer active in
#   the identity provider. Anyone holding the key can still authenticate as the service account. Muster
#   identifies creators from the Admin Activity audit log (retained by Google for 400 days); older keys
#   without a recorded creator are omitted.
# custom:
#   id: sa_key_creator_left
#   kind: type
#   short: Key from a leaver
#   severity: high
#   step: app_state
#   updated: '2026-11-30'
#   fix:
#   - Identify what uses the key, migrate it to a new key or workload identity, and delete the old key.
#   - If the key must remain active, accept the issue with a waiver naming its new owner.
package muster.checks.sa_key_creator_left

import rego.v1
