# Minimal Permissions per Vendor

Muster only issues read-only requests toward vendors (no `PUT`, `PATCH`, or `DELETE`, and `POST` only on OAuth token endpoints and read-only query RPCs). Some vendor endpoints require an admin role or OAuth scope that can also write on the vendor side because the vendor does not offer a narrower read-only alternative; those cases are called out explicitly below.

## Okta

Muster supports an Okta API token (`MUSTER_OKTA_TOKEN`) or an OAuth 2.0 API Service App (`MUSTER_OKTA_CLIENT_ID` + `MUSTER_OKTA_PRIVATE_KEY`).

### OAuth 2.0 Service App Scopes (`OKTA_SCOPES`)

Muster requests only read-only scopes:

- `okta.users.read`
- `okta.groups.read`
- `okta.apps.read`
- `okta.logs.read`
- `okta.roles.read`
- `okta.schemas.read`
- `okta.userTypes.read`
- `okta.profileMappings.read`

### Admin Roles (API Token or Service App)

A single Okta read-only role does not cover every Okta endpoint today:

| Read | Endpoint | Minimum role | Without it |
| --- | --- | --- | --- |
| Users, groups, group rules (status only), Group Push mappings, System Log | `/api/v1/users`, `/groups`, `/groups/rules`, `/apps/*/group-push/mappings`, `/logs` | Read-only Administrator | Core directory/rule/push checks fail |
| Profile schemas and user types | `/api/v1/meta/types/user`, `/api/v1/meta/schemas/user/default` | **Organization Administrator** (Read-only Administrator receives HTTP 403) | `custom_type_attribute` check reports `config_not_read` |
| Admin role assignees | `/api/v1/iam/assignees/users` | **Super Administrator** (Read-only Administrator receives HTTP 403) | `admin_role_not_read` risk shown instead of admin roles |

## Google Workspace

Muster uses a Google service account with a custom read-only admin role (read users, groups, and org units) and does **not** require domain-wide delegation for core directory reads. (`MUSTER_GOOGLE_WORKSPACE_DOMAIN` is required because Google rejects `customer=my_customer` with HTTP 400 for non-delegated service accounts.)

### Default Scopes (`WORKSPACE_SCOPES`)

- `https://www.googleapis.com/auth/admin.directory.group.readonly`
- `https://www.googleapis.com/auth/admin.directory.user.readonly`

### Optional / Opt-in Scopes

- **Admin role assignments**:
  - `https://www.googleapis.com/auth/admin.directory.rolemanagement.readonly` (reads built-in and custom admin roles and user/group role assignments; when missing, `admin_role_not_read` is reported).
- **Admin audit log (`changes`)**:
  - Recommended: `https://www.googleapis.com/auth/logging.read` (Cloud Logging with `MUSTER_GOOGLE_ORGANIZATION` and `roles/logging.viewer` on the organization; no user delegation needed).
  - Fallback (without `MUSTER_GOOGLE_ORGANIZATION`): `https://www.googleapis.com/auth/admin.reports.audit.readonly` (requires domain-wide delegation).
- **Leaver OAuth tokens & app passwords (`MUSTER_GOOGLE_RESIDUAL=true`)**:
  - `https://www.googleapis.com/auth/admin.directory.user.security` (Google offers no read-only variant; Muster issues `GET` requests only).
- **Group settings (`MUSTER_GOOGLE_GROUP_SETTINGS=true`)**:
  - `https://www.googleapis.com/auth/apps.groups.settings` (Google offers no read-only variant; Muster issues `GET` requests only).

## Google Cloud (GCP)

Muster uses a service account on the target project/folder/organization.

### Default Scope (`GCP_SCOPES`)

- `https://www.googleapis.com/auth/cloud-platform.read-only` (used for IAM policy binding reads via `getIamPolicy`).

### Optional Full Scope (`CLOUD_PLATFORM_SCOPE`)

- `https://www.googleapis.com/auth/cloud-platform` is requested **only** when `MUSTER_GCP_EFFECTIVE_ACCESS=true` or `MUSTER_GOOGLE_ORGANIZATION` is set (Google's Role API, Policy Troubleshooter, and Workforce Identity Federation endpoints reject `cloud-platform.read-only`). The service account's IAM roles keep access strictly read-only.

### Minimal IAM Roles

- `roles/iam.securityReviewer` — IAM policy bindings (`getIamPolicy`), role permissions, Workforce Identity Federation pools/providers, and Policy Troubleshooter (with `roles/cloudasset.viewer` when scanning across resources).
- `roles/logging.viewer` — key creation and `SetIamPolicy` actor attribution in Admin Activity logs.
- `roles/serviceusage.apiKeysViewer` — API key inventory (`apiKeys.list`).

## Slack

Muster separates bot-token reads from SCIM so it never competes with your IdP for a single exclusive SCIM token. Slack workspace **user groups** (`usergroups.list`) are Slack objects, not IdP groups.

### Bot Token Scopes

- **Required (seat tier, any plan)**:
  - `users:read`
  - `users:read.email`
- **Optional (paid plans, `path: usergroup`)**:
  - `usergroups:read`

### Optional Tokens

- **SCIM (`MUSTER_SLACK_SCIM_TOKEN`, Business+ / Enterprise Grid, `path: group`)**: opt-in SCIM bearer token to read IdP-synced groups (`SCIM/Groups`). When omitted, `path: auto` falls back to seat presence instead of taking an exclusive SCIM token.
- **App install log (`MUSTER_SLACK_ADMIN_TOKEN`)**: opt-in workspace admin user token (`admin` scope) used solely to read `team.integrationLogs` for `app_owner_left` checks. Because Slack's `admin` scope is read+write, this token is never required and only used for `GET team.integrationLogs`.
