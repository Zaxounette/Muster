# METADATA
# title: App user provisioning sync errors in Okta
# description: Okta reports a user's app assignment in OUT_OF_SYNC or ERROR state, such as an exhausted
#   license pool, an invalid org unit path, or a conflicting unmanaged account. Provisioning and deprovisioning
#   updates for that user do not reach the app.
# custom:
#   id: app_user_sync_error
#   kind: type
#   short: App sync error
#   severity: high
#   step: push
#   group: apps
#   updated: '2026-11-28'
#   fix:
#   - Open the app's Assignments tab in Okta and read the sync error message for the user.
#   - Fix the underlying cause (such as license availability, org unit path, or conflicting account) and
#     retry provisioning.
package muster.checks.app_user_sync_error

import rego.v1
