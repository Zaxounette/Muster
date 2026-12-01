# METADATA
# title: User types that lack attributes that rules read
# description: Okta evaluates missing profile properties on a user type as null. Users with that type never
#   match rules or baselines reading the attribute and silently miss expected access.
# custom:
#   id: custom_type_attribute
#   kind: type
#   short: User type lacks attribute
#   severity: high
#   step: idp_profile
#   updated: '2026-11-30'
#   fix:
#   - Add the missing attribute to the user type profile in Okta, or update the rule so it no longer reads
#     it.
package muster.checks.custom_type_attribute

import rego.v1
