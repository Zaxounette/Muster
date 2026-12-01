# METADATA
# title: Members that no baseline expects
# description: These users belong to a baseline-granted group without matching any baseline. Stopped or
#   deleted rules leave existing members behind, and manually added members sit outside rule automation.
# custom:
#   id: unexplained_member
#   kind: type
#   short: Unexpected member
#   severity: medium
#   step: idp_group
#   updated: '2026-11-30'
#   fix:
#   - Remove the user from the group in the identity provider, or update a baseline to include them.
#   - If membership is intentional, accept the issue with a waiver.
package muster.checks.unexplained_member

import rego.v1
