# METADATA
# title: Auto-forwarding active on deactivated or suspended mailbox
# description: A deactivated, suspended, or archived account has an active mail auto-forwarding rule configured.
#   Incoming mail continues to forward to an external or personal address after the user leaves.
# custom:
#   id: gmail_forwarding_leaver
#   kind: type
#   short: Leaver mailbox auto-forwarding
#   severity: high
#   step: app_state
#   group: people
#   updated: '2026-11-28'
#   fix:
#   - Disable auto-forwarding and remove forwarding addresses on the account in mail settings.
#   - Audit the destination address for sensitive mail delivered after the departure date.
package muster.checks.gmail_forwarding_leaver

import rego.v1
