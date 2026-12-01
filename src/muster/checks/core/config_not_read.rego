# METADATA
# title: Configuration checks that the integration cannot read
# description: The integration cannot read part of the tool's configuration. Risks from that section retain
#   their previous state until a read succeeds.
# custom:
#   id: config_not_read
#   kind: type
#   short: Configuration not read
#   severity: medium
#   step: app_state
#   updated: '2026-11-30'
#   fix:
#   - Check the error details; a refused read usually requires granting a read permission on the integration.
#   - Run a test read in Integrations. This issue closes after the next full sync that reads the section.
package muster.checks.config_not_read

import rego.v1
