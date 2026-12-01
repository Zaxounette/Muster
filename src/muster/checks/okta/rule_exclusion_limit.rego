# METADATA
# title: Group rules near the Okta exclusion limit
# description: Okta limits each group rule to 100 excluded users. A rule at the limit cannot accept additional
#   exclusions.
# custom:
#   id: rule_exclusion_limit
#   kind: type
#   short: Rule near exclusion limit
#   severity: low
#   step: rule
#   group: limits
#   updated: '2026-11-30'
#   fix:
#   - Remove unnecessary exclusions, or refine the rule expression so it no longer matches those users.
package muster.checks.rule_exclusion_limit

import rego.v1
