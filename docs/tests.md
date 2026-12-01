# What Muster tests

Muster defines all test titles, descriptions, and default fix steps in YAML catalogs (`src/muster/finding_types.yaml` and `src/muster/connectors/*_types.yaml`). You can toggle individual tests on or off in **Settings › Tests** (`PUT /api/v1/finding-types/{id}/enabled`). For how the evaluation chain works, see [concepts.md](concepts.md).

## Access tests (`kinds`)

These tests run across every baseline grant and lifecycle:

| ID | Title | Step |
| --- | --- | --- |
| `systemic` | Push failure | Upstream push / provisioning |
| `stuck` | Access missing | Past SLA |
| `transient` | Access not there yet | Inside SLA |
| `config` | Configuration | Setup / configuration |
| `out-of-band` | Changed outside the identity provider | App-side change |
| `retained_access` | Access after the exit | Leaver exit |
| `stale_access` | Old access | Mover cleanup |
| `unmanaged_account` | Account not in the identity provider | Directory join |
| `connector_stale` | No successful read | Integration health |
| `dormant_service_credential` | Dormant or unrotated service credentials | `app_state` |

## Core tests

Vendor-neutral tests run by Core on every full sync (`src/muster/finding_types.yaml`):

| ID | Title | Step |
| --- | --- | --- |
| `unexplained_member` | Members that no baseline expects | `idp_group` |
| `rule_invalid` | Access rules marked invalid by the identity provider | `rule` |
| `rule_cascade` | Access rules that depend on other rules | `rule` |
| `unprovisioned_account` | App accounts that the identity provider did not provision | `app_state` |
| `email_mismatch` | App accounts whose email differs from the identity provider | `idp_profile` |
| `subaddress_leaver_shadow` | Shadow app accounts using +tag sub-addressing | `idp_profile` |
| `dormant_active_account` | Active accounts with no sign-in for more than 90 days | `idp_profile` |
| `duplicate_app_accounts` | Apps with two accounts for one email | `app_state` |
| `duplicate_people` | Identity provider users with the same name | `idp_profile` |
| `placeholder_email` | Identity provider users with a placeholder email | `idp_profile` |
| `admin_role` | Admin accounts without an approved exception | `app_state` |
| `attribute_missing` | Users missing an attribute read by a baseline | `idp_profile` |
| `config_not_read` | Configuration checks that the integration cannot read | `app_state` |
| `admin_role_not_read` | Admin roles that the integration cannot read | `app_state` |
| `extra_app_member` | App members added outside the identity provider | `app_state` |
| `unused_grant` | Unused access | `app_state` |
| `admin_waiver_stale_after_move` | Admin waivers still active after a role or department change | `idp_profile` |
| `direct_app_assignment` | Active movers with individual app assignments | `idp_group` |
| `waived_leaver_excess_access` | Waived leavers keeping groups, admin roles, or OAuth tokens | `app_state` |
| `provisioning_admin_broken` | Provisioning integration admin account is broken | `push` |

## Okta tests

Run by the Okta integration (`src/muster/connectors/okta_types.yaml`):

| ID | Title | Step |
| --- | --- | --- |
| `custom_type_attribute` | User types that lack attributes that rules read | `idp_profile` |
| `mapping_group_expression` | Profile mappings that read group membership | `idp_profile` |
| `rule_targets` | Group rules near the Okta target group limit | `rule` |
| `rule_capacity` | Group rule count near the Okta limit | `rule` |
| `rule_excluded_person` | Users excluded from a group rule | `rule` |
| `rule_exclusion_limit` | Group rules near the Okta exclusion limit | `rule` |
| `import_safeguard_stop` | HR imports halted by an import safeguard | `idp_profile` |
| `import_failed` | Failed HR imports | `idp_profile` |
| `import_stale` | Stale HR imports | `idp_profile` |
| `active_after_termination` | Accounts still active after HR end date | `idp_profile` |
| `termination_lag` | Accounts deactivated late after HR end date | `idp_profile` |
| `app_deactivation_off` | Apps where Okta does not deactivate users | `app_state` |
| `joiner_stuck_staged` | New hires stuck in Staged or Provisioned past hire date | `idp_profile` |
| `premature_access` | Accounts active before hire date | `idp_profile` |
| `suspended_split_brain` | Suspended Okta accounts with active app access or past end date | `app_state` |
| `active_after_contract_end` | Accounts still active after contract end date | `idp_profile` |
| `group_push_and_assign_conflict` | Groups used for both App Assignment and Group Push | `push` |
| `baseline_group_app_mastered` | Baseline groups mastered by an external app | `rule` |
| `app_group_priority_conflict` | App group priority conflicts on user profiles | `idp_profile` |
| `app_user_sync_error` | App user provisioning sync errors in Okta | `push` |
| `orphaned_api_token` | Okta API tokens whose creator is inactive or missing | `idp_profile` |
| `unknown_inbound_idp` | Inbound identity providers without an approved exception | `idp_profile` |

## Google Workspace tests

Group, delegation, OAuth, licensing, OU, and offboarding tests (`src/muster/finding_types.yaml`):

| ID | Title | Step |
| --- | --- | --- |
| `group_external_members` | Baseline groups with external members | `app_state` |
| `group_self_join` | Baseline groups that people can join without approval | `app_state` |
| `group_allows_external` | Groups that carry cloud access and allow external members | `app_state` |
| `group_who_can_add` | Baseline groups allowing member additions outside push | `app_state` |
| `group_unexpected_owner` | Baseline groups with unexpected owners or managers | `app_state` |
| `group_is_dynamic` | Baseline targets a dynamic group | `app_state` |
| `group_contains_org_wide` | Baseline groups containing all-users org-wide member | `app_state` |
| `gmail_delegate_risk` | Gmail mailbox delegates with failing IAM state | `app_state` |
| `gmail_forwarding_leaver` | Auto-forwarding active on deactivated or suspended mailbox | `app_state` |
| `calendar_delegate_risk` | Calendar delegates with failing identity state | `app_state` |
| `shared_drive_direct_leaver` | Direct shared drive permissions held by inactive or unmanaged accounts | `app_state` |
| `workspace_sheet_iam_risk` | Spreadsheet permissions held by inactive or unmanaged accounts | `app_state` |
| `rehire_inherited_access` | Rehired account inherited pre-exit groups or tokens | `app_state` |
| `oauth_token_leaver` | Active OAuth tokens on accounts that left | `app_state` |
| `oauth_high_privilege_grant` | High-privilege OAuth or delegation grants without an active owner | `app_state` |
| `unapproved_wide_oauth_grant` | Active accounts holding unapproved wide-scope OAuth grants | `app_state` |
| `inactive_admin_role` | Inactive accounts that still hold an admin role | `app_state` |
| `break_glass_no_2sv` | App super admins without 2-step verification | `app_state` |
| `cloud_identity_fallback` | App accounts still active after identity provider offboarding | `app_state` |
| `suspended_in_privileged_group` | Suspended accounts still in privileged groups | `app_state` |
| `workspace_ou_mismatch` | App users in an unexpected organizational unit | `app_state` |
| `workspace_license_missing` | Active baseline users without an app license | `app_state` |
| `suspended_holds_license` | Suspended accounts that still hold a paid app license | `app_state` |
| `hidden_gal_unmanaged` | Active unmanaged accounts hidden from the directory address list | `app_state` |

## Google Cloud tests

Run by the GCP integration (`src/muster/connectors/gcp_types.yaml`):

| ID | Title | Step |
| --- | --- | --- |
| `sa_key_creator_left` | Service account keys created by departed users | `app_state` |
| `api_key_creator_left` | API keys created by departed users | `app_state` |
| `direct_user_bindings` | Direct user bindings in Google Cloud | `app_state` |
| `gcp_deleted_iam_tombstone` | Deleted IAM tombstones in Google Cloud | `app_state` |
| `gcp_broad_sa_impersonation` | Broad service account impersonation roles in Google Cloud | `app_state` |
| `gcp_external_iam_principal` | External-domain principals in Google Cloud IAM | `app_state` |
| `gcp_public_iam_binding` | Google Cloud roles open to allUsers or allAuthenticatedUsers | `app_state` |
| `gcp_wif_unrestricted_provider` | Federated identity pool providers with empty attributeCondition | `app_state` |
| `gcp_default_sa_privileged` | Default Google Cloud service accounts with Owner or Editor | `app_state` |
| `gcp_custom_role_escalation` | Custom Google Cloud roles with escalation permissions | `app_state` |
| `gcp_primitive_owner_editor_binding` | Standing Owner or Editor bindings in Google Cloud | `app_state` |
| `gcp_hmac_key_leaver_or_aged` | Storage HMAC keys older than rotation limit or owned by leavers | `app_state` |
| `gcp_project_ssh_metadata_key` | Project-wide SSH keys in Compute Engine metadata | `app_state` |
| `gcp_bucket_iam_risk` | Cloud Storage bucket IAM bindings outside baseline access | `app_state` |
| `gcp_sa_resource_iam_risk` | Service account resource-level IAM risks in Google Cloud | `app_state` |
| `gcp_bigquery_dataset_iam_risk` | BigQuery dataset ACL risks in Google Cloud | `app_state` |
| `gcp_domain_wide_iam_binding` | Domain-wide IAM bindings in Google Cloud | `app_state` |
| `gcp_broad_principalset_wildcard` | Wildcard principalSet bindings in Google Cloud | `app_state` |

## Slack tests

Run by the Slack integration (`src/muster/connectors/slack_types.yaml`):

| ID | Title | Step |
| --- | --- | --- |
| `app_owner_left` | Slack apps owned by departed users | `app_state` |
| `slack_guest_no_expiration` | Active Slack guests with no expiration date | `app_state` |
| `slack_guest_past_expiration` | Active Slack guests past their expiration date | `app_state` |
| `slack_guest_orphaned_sponsor` | Active Slack guests whose sponsor left | `app_state` |
| `slack_inactive_admin_role` | Deactivated Slack accounts that still hold admin flags | `app_state` |
| `slack_primary_owner_unmanaged` | Slack primary owner is deactivated or unmanaged in the identity provider | `app_state` |
| `slack_guest_in_usergroup` | Active Slack guests inside baseline user groups | `app_state` |

For integration credentials and optional scopes, see [integrations.md](integrations.md).

## Custom OPA/Rego tests

You can add custom read-only policy checks as `.rego` files (OPA Rego v1) in a local directory configured via `MUSTER_CUSTOM_CHECKS_DIR`.

Each `.rego` file declares a `# METADATA` header above `package muster.checks.<id>` and a `deny` rule evaluated in-process against Muster's normalized inventory:

```rego
# METADATA
# title: Users missing a department attribute
# description: Flags active users without a department attribute.
# custom:
#   id: missing_department
#   short: Missing department
#   severity: medium
#   step: idp_profile
#   group: people
#   updated: 2026-12-01
#   fix:
#     - Populate the department attribute in your identity provider.
package muster.checks.missing_department

import rego.v1

deny contains finding if {
  some u in input.active_users
  not u.attributes.department
  finding := {
    "subject": u.email,
    "user_id": u.id,
    "item": "active user has no department attribute",
  }
}
```

Custom checks follow the same toggle and exception workflows in **Settings › Tests** and must be regular `.rego` files inside `MUSTER_CUSTOM_CHECKS_DIR` (symlinks are rejected).
