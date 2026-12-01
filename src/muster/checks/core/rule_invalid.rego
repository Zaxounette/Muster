# METADATA
# title: Access rules marked invalid by the identity provider
# description: An invalid rule grants no access. Usually an attribute or target group referenced by the
#   rule no longer exists.
# custom:
#   id: rule_invalid
#   kind: type
#   short: Invalid rule
#   severity: high
#   step: rule
#   updated: '2026-11-30'
#   fix:
#   - Open the rule in the identity provider, fix the broken reference, and reactivate it.
package muster.checks.rule_invalid

import rego.v1
