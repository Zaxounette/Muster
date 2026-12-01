# METADATA
# title: Access rules that depend on other rules
# description: This rule reads membership of a group populated by another rule. Cascaded rules evaluate
#   more slowly, delaying access provisioning.
# custom:
#   id: rule_cascade
#   kind: type
#   short: Rule depends on a rule
#   severity: low
#   step: rule
#   updated: '2026-11-30'
#   fix:
#   - Update the rule to evaluate profile attributes directly instead of another rule's group.
package muster.checks.rule_cascade

import rego.v1
