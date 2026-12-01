# METADATA
# title: Shadow app accounts using +tag sub-addressing
# description: An active app account uses a +tag sub-addressed email (for example alice+app@) whose base
#   email matches a departed user or an existing primary account. Exact email matching does not link +tag
#   addresses, allowing the shadow account to retain access after offboarding.
# custom:
#   id: subaddress_leaver_shadow
#   kind: type
#   short: +tag shadow account
#   severity: high
#   step: idp_profile
#   group: people
#   updated: '2026-11-30'
#   fix:
#   - Deactivate or remove the +tag shadow account in the app.
#   - Require users to sign in through the identity provider using their primary work email.
package muster.checks.subaddress_leaver_shadow

import rego.v1
