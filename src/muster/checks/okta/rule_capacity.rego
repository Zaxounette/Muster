# METADATA
# title: Group rule count near the Okta limit
# description: Okta allows up to 2,000 group rules per org. Once reached, no new group rules can be created.
# custom:
#   id: rule_capacity
#   kind: type
#   short: Rule count near limit
#   severity: low
#   step: rule
#   group: limits
#   updated: '2026-11-30'
#   fix:
#   - Remove obsolete rules that no baseline depends on.
package muster.checks.rule_capacity

import rego.v1
