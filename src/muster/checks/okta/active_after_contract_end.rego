# METADATA
# title: Accounts still active after contract end date
# description: The contract end date on the Okta profile is more than 4 hours in the past, but the account
#   is still active. The contractor keeps all access.
# custom:
#   id: active_after_contract_end
#   kind: type
#   short: Active after contract end
#   severity: high
#   step: idp_profile
#   group: people
#   updated: '2026-11-28'
#   fix:
#   - Deactivate the account in Okta, or extend the contract end date in the HR record.
package muster.checks.active_after_contract_end

import rego.v1
