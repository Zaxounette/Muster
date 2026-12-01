# Integrations

Every vendor connection in Muster is a read-only integration. You can configure integrations with environment variables or in **Settings › Integrations**, which asks only for connection credentials and identifiers (all capabilities are enabled by default, and individual tests can be turned on or off on the **Tests** page).

## Quick selection

- Set `MUSTER_PLUGINS=okta,workspace,gcp,slack` (or `MUSTER_CONNECTORS=live` when `MUSTER_PLUGINS` is empty).
- Use `MUSTER_CONNECTORS=demo_data` for the built-in synthetic tenant, or `none` (default) to start with zero integrations and configure them in the UI.
- Built-in retries: every HTTP read retries up to 3 times on `408`, `429`, `5xx`, and network errors (honoring `Retry-After` or exponential backoff), and never retries `400`/`401`/`403`/`404`.

## Okta

Okta serves as a directory integration (users, groups, Group Push mappings, group rules, profile mappings, and System Log events).

1. **Credentials (choose one):**
   - **API Service App (recommended):** Set `MUSTER_OKTA_ORG_URL`, `MUSTER_OKTA_CLIENT_ID`, `MUSTER_OKTA_PRIVATE_KEY` (PEM), and optionally `MUSTER_OKTA_KEY_ID`. Turn off **Require DPoP** in Okta and grant `okta.users.read`, `okta.groups.read`, `okta.apps.read`, `okta.logs.read`, `okta.roles.read`, `okta.schemas.read`, `okta.userTypes.read`, and `okta.profileMappings.read`.
   - **SSWS API token:** Set `MUSTER_OKTA_ORG_URL` and `MUSTER_OKTA_TOKEN`.
2. **Admin role in Okta:** Assign **Organization Administrator** to read profile schemas (read-only/custom roles return HTTP 403 on `/api/v1/meta/schemas/`). Reading `/api/v1/iam/assignees/users` for admin-role checks requires **Super Administrator**; without it, Muster reports `admin_role_not_read` and continues all other checks.
3. **Group Push & HR end date:** Muster auto-discovers active Okta apps for Group Push. Power users can override via environment variables (`MUSTER_OKTA_PUSH_APPS`, `MUSTER_OKTA_PUSH_APP_ID`, `MUSTER_OKTA_TERMINATION_ATTRIBUTE`).

## Google Workspace

Google Workspace provides user/account state, group membership, nested-group expansion, and security audits.

1. **Required settings:** Set `MUSTER_GOOGLE_SERVICE_ACCOUNT_FILE` (or `MUSTER_GOOGLE_SERVICE_ACCOUNT_JSON`) and `MUSTER_GOOGLE_WORKSPACE_DOMAIN`.
2. **Service account role:** Grant a custom read-only admin role covering users, groups, and org units (no domain-wide delegation required for core reads).
3. **Admin audit logs without delegation:** Muster automatically discovers your Google Cloud organization ID from the service account credentials (set `MUSTER_GOOGLE_ORGANIZATION` only as an optional env-var override in multi-org setups). Enable **Google Cloud Platform sharing options** in Google Admin (`Account settings > Legal and compliance > Sharing options`) and grant `roles/logging.viewer` on the organization so Muster reads `admin.googleapis.com` events from Cloud Logging instead of the Reports API.
4. **Capabilities & env-var overrides:** All Workspace plugin capabilities default to enabled (`MUSTER_GOOGLE_RESIDUAL`, `MUSTER_GOOGLE_GMAIL_DELEGATION`, `MUSTER_GOOGLE_CALENDAR_DELEGATION`, `MUSTER_GOOGLE_LICENSING`, `MUSTER_GOOGLE_DRIVE_AUDIT`, `MUSTER_GOOGLE_GROUP_ADMIN_ROLES` all default to `true`; set any to `false` via env vars if needed). Set `MUSTER_GOOGLE_GROUP_SETTINGS=true` to read group self-join/external settings (`apps.groups.settings`), and optionally `MUSTER_GOOGLE_OKTA_API_ADMIN` or `MUSTER_GOOGLE_OAUTH_ALLOWLIST` via env vars.

## Google Cloud (GCP)

GCP verifies IAM bindings, Workforce Identity Federation pools, and cloud-level risks.

1. **Required settings:** `MUSTER_GOOGLE_SERVICE_ACCOUNT_FILE` (or `MUSTER_GOOGLE_SERVICE_ACCOUNT_JSON`), plus a group directory integration (`workspace` or `demo_data`).
2. **IAM roles & capabilities:**
   - Base IAM binding reads use `cloud-platform.read-only`.
   - Policy Troubleshooter effective-access (`MUSTER_GCP_EFFECTIVE_ACCESS`, default `true`), BigQuery/GCS/HMAC audits (`MUSTER_GCP_BIGQUERY_AUDIT`, default `true`), key-creator, and Workforce Identity Federation checks use `cloud-platform` scope with read-only IAM roles (`roles/iam.securityReviewer`, `roles/logging.viewer`, `roles/serviceusage.apiKeysViewer`, and `roles/cloudasset.viewer` for organization-wide direct-user binding scans using the auto-discovered organization ID or `MUSTER_GOOGLE_ORGANIZATION` override).
3. **Proof strength:** Expanded group membership + resolved binding gives `verified_at_app`; conditional bindings or unexpanded groups report `config_and_logs`.

## Slack

Slack supports three assurance tiers—Muster never requires a premium token to start:

| Path (`path:` in spec) | Credential | What it proves | Plan |
| --- | --- | --- | --- |
| `seat` | `MUSTER_SLACK_TOKEN` (`users:read`, `users:read.email`) | Account exists, active, member vs. guest | Any |
| `usergroup` | Same bot token + `usergroups:read` | Membership in a Slack workspace user group | Pro+ |
| `group` | `MUSTER_SLACK_SCIM_TOKEN` (optional) | IdP group membership synced via SCIM | Business+ / Grid |
| `auto` (default) | Uses `group` if SCIM token is set, else `seat` | Never guesses a user group is an IdP group | Any |

Optional `MUSTER_SLACK_ADMIN_TOKEN` (`admin` scope) enables `app_owner_left` checks via `team.integrationLogs`. To test Slack scopes read-only from the CLI:

```bash
export MUSTER_SLACK_TOKEN=xoxb-...
python scripts/slack-check.py --group sales-emea
```

## Validating against a live tenant

Run a read-only field-contract check against all configured integrations (writes redacted timing/presence reports to `reports/`):

```bash
python -m muster.validate slack okta workspace gcp --out reports
```

## Custom integrations (plugins)

Third-party plugins register via standard Python entry points—no core fork needed:

```toml
[project.entry-points."muster.plugins"]
acme = "acme_watch.plugin:PLUGIN"
```

- Implement a `PluginSpec` with narrow read-only contracts (`people`, `idp_group`, `push_mapping`, `rule_status`, `group_email`, `group_members`, `expand_members`, `observe`, optional `RemovalProbe`, `ChangeLog`, `ConfigAudit`, `test_read`, and `remedy`).
- Prefix your setting names with your plugin ID (for example `acme_token`); core setting names are rejected on load.
- Plugins run in-process with access to configured credentials, so install only pinned, reviewed packages.

For settings reference, see [configuration.md](configuration.md). For every test Muster runs, see [tests.md](tests.md).
