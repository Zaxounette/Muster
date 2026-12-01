# METADATA
# title: Profile mappings that read group membership
# description: Okta does not re-evaluate isMemberOfGroup or isMemberOfGroupName expressions when group membership
#   changes, leaving stale values in the downstream app.
# custom:
#   id: mapping_group_expression
#   kind: type
#   short: Mapping reads groups
#   severity: medium
#   step: idp_profile
#   updated: '2026-11-30'
#   fix:
#   - Replace the group expression with Group Push or an attribute set by a rule.
package muster.checks.mapping_group_expression

import rego.v1
