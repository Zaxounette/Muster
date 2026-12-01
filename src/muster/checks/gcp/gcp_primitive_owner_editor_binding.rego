# METADATA
# title: Standing Owner or Editor bindings in Google Cloud
# description: A standing full-scope roles/owner (can modify IAM policies outside the identity provider
#   and baselines) or roles/editor (broad write access across every service, past any service-scoped baseline)
#   is bound to a user or group without an approved, expiring exception.
# custom:
#   id: gcp_primitive_owner_editor_binding
#   kind: type
#   short: Standing Owner or Editor
#   severity: high
#   step: app_state
#   updated: '2026-11-29'
#   fix:
#   - Replace roles/owner or roles/editor with service-scoped predefined roles granted through an identity
#     provider group.
#   - If standing Owner or Editor access is required, accept the row with a waiver (an owner, a reason,
#     and an end date).
package muster.checks.gcp_primitive_owner_editor_binding

import rego.v1
