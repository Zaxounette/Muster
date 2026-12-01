# METADATA
# title: App group priority conflicts on user profiles
# description: An active user belongs to two or more Okta groups assigned to the same app with conflicting
#   profile attributes such as orgUnitPath or license SKU. Okta applies the higher-priority group, which
#   can silently keep old values on mover transitions.
# custom:
#   id: app_group_priority_conflict
#   kind: type
#   short: App group priority conflict
#   severity: medium
#   step: idp_profile
#   updated: '2026-11-28'
#   fix:
#   - Align the conflicting group profile attributes, or update app group priority order in Okta.
package muster.checks.app_group_priority_conflict

import rego.v1
