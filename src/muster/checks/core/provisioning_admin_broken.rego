# METADATA
# title: Provisioning integration admin account is broken
# description: The admin account configured for identity provider provisioning is missing, suspended, archived,
#   or no longer holds admin privileges in the app. Automated user and group provisioning can fail silently
#   until an active admin account is restored.
# custom:
#   id: provisioning_admin_broken
#   kind: type
#   short: Provisioning admin broken
#   severity: high
#   step: push
#   group: apps
#   updated: '2026-11-28'
#   fix:
#   - Check the provisioning admin account in the app admin console and restore it or assign an active Super
#     Admin.
#   - Update the provisioning credentials in the identity provider and the integration settings.
package muster.checks.provisioning_admin_broken

import rego.v1
