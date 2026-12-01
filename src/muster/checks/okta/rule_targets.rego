# METADATA
# title: Group rules near the Okta target group limit
# description: Okta limits each group rule to 100 target groups. A rule at the limit cannot add new target
#   groups.
# custom:
#   id: rule_targets
#   kind: type
#   short: Rule near target limit
#   severity: low
#   step: rule
#   group: limits
#   updated: '2026-11-30'
#   fix:
#   - Split the rule before it reaches the 100-group limit.
package muster.checks.rule_targets

import rego.v1
