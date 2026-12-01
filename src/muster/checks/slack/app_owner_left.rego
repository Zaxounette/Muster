# METADATA
# title: Slack apps owned by departed users
# description: A Slack app or integration remains enabled, but the user who added it is deactivated in Slack.
#   Its tokens stay active without an owner. Muster reads the app install log using an optional admin user
#   token; without that token, this test does not run.
# custom:
#   id: app_owner_left
#   kind: type
#   short: App from a leaver
#   severity: medium
#   step: app_state
#   updated: '2026-11-30'
#   fix:
#   - Reassign the app to an active owner in Slack app settings, or remove it.
#   - If the app must stay enabled, accept the issue with a waiver naming its new owner.
package muster.checks.app_owner_left

import rego.v1
