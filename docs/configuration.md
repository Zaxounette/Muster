# Configuration

Every Muster setting uses the `MUSTER_` prefix (see [`.env.example`](../.env.example)). Any `MUSTER_<NAME>` variable not listed as a core setting is passed through to the integration plugin that declares it.

## Settings

| Variable | Default | Description |
| --- | --- | --- |
| `MUSTER_ENV` | `production` | Set to `dev` for local development only (relaxes private outbound destination guards and insecure-cookie warnings). |
| `MUSTER_LOG_LEVEL` | `INFO` | Python logging level. |
| `MUSTER_MODE` | `all` | Process role: `all`, `api` (HTTP only), or `worker` (background syncs only). |
| `MUSTER_RUN_MIGRATIONS` | `true` | Run Alembic migrations on startup. Set `false` when running migrations as a separate job. |
| `MUSTER_ALEMBIC_CONFIG` | `alembic.ini` | Path to `alembic.ini` used by startup migrations (set to `/app/alembic.ini` in the container). |
| `MUSTER_DATABASE_URL` | `sqlite+pysqlite:///./baseline.db` | Database URL. Use `postgresql+psycopg://...` in production. |
| `MUSTER_SPEC_PATH` | `specs/acme.yaml` | Path to the baseline YAML imported as version 1 on first boot. |
| `MUSTER_TENANT` | `7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e` | Canonical lowercase UUID v4 tenant ID; must match `tenant` in your spec. |
| `MUSTER_LEAVER_WATCH_DAYS` | `30` | Days after exit during which a leaver's access continues to be checked. |
| `MUSTER_MOVER_WATCH_DAYS` | `30` | Days after a move during which proven removals remain watched. |
| `MUSTER_DEMO_DATA_LIFECYCLE` | `true` | Demo tenant only: include scripted leavers and movers. |
| `MUSTER_HIRE_DATE_ATTRIBUTE` | `hireDate` | IdP profile attribute holding each user's hire date. |
| `MUSTER_USAGE_DAYS` | `90` | Days without activity before a grant triggers an `unused_grant` finding. |
| `MUSTER_SERVICE_CREDENTIAL_DORMANT_DAYS` | `90` | Days without use before a service credential is flagged as dormant. |
| `MUSTER_SERVICE_CREDENTIAL_MAX_AGE_DAYS` | `180` | Days before an unrotated service credential is flagged. |
| `MUSTER_API_TOKENS` | empty | Comma-separated static bearer tokens. In `legacy` mode, leaving this empty refuses startup unless `MUSTER_ALLOW_OPEN_API=true`. |
| `MUSTER_ALLOW_OPEN_API` | `false` | Allow `legacy` mode to start without tokens as an open API (local demos/tests only). |
| `MUSTER_AUTH_MODE` | `legacy` | `legacy` (static tokens) or `team` (local sign-in, sessions, tenant API tokens). |
| `MUSTER_API_TOKEN_ROLE` | `tenant_admin` | Role granted to static `MUSTER_API_TOKENS` callers. |
| `MUSTER_DEFAULT_ROLE` | `viewer` | Default role assigned to newly created accounts. |
| `MUSTER_SESSION_COOKIE_NAME` | `muster_session` | Name of the HTTP-only session cookie in `team` mode. |
| `MUSTER_CSRF_COOKIE_NAME` | `muster_csrf` | Name of the CSRF cookie paired with the `X-CSRF-Token` header. |
| `MUSTER_SESSION_COOKIE_SECURE` | `true` | Require HTTPS for session cookies. Set `false` only for plain-HTTP local dev. |
| `MUSTER_SESSION_IDLE_MINUTES` | `480` | Idle session timeout in minutes. |
| `MUSTER_SESSION_ABSOLUTE_MINUTES` | `10080` | Maximum session lifetime in minutes (7 days). |
| `MUSTER_BOOTSTRAP_ADMIN_EMAIL` | empty | One-shot admin email created on first boot when the database has no users. |
| `MUSTER_BOOTSTRAP_ADMIN_PASSWORD` | empty | Password for the one-shot bootstrap admin. |
| `MUSTER_SCHEDULER_ENABLED` | `true` | Enable background sync loops (set `false` in tests). |
| `MUSTER_RUN_ON_STARTUP` | `true` | Run one full sync immediately at startup. |
| `MUSTER_TIER_FAST_SECONDS` | `300` | Fast sync interval in seconds (Workspace groups, Slack seats); `0` disables. |
| `MUSTER_TIER_MEDIUM_SECONDS` | `900` | Medium sync interval in seconds (GCP IAM & federation); `0` disables. |
| `MUSTER_TIER_FULL_SECONDS` | `3600` | Full sync and SLA backstop interval in seconds; `0` disables. |
| `MUSTER_HISTORY_RETENTION_DAYS` | `0` | Prune closed history periods older than this many days (`0` keeps all history). |
| `MUSTER_SYNTHETIC_HISTORY` | `true` | Demo tenant only: backfill scripted history on startup. |
| `MUSTER_CONNECTORS` | `none` | Preset when `MUSTER_PLUGINS` is empty: `none`, `demo_data`, or `live`. |
| `MUSTER_PLUGINS` | empty | Comma-separated integration plugin IDs (e.g. `okta,workspace,gcp,slack`). |
| `MUSTER_CORS_ORIGINS` | empty | Comma-separated allowed browser origins (empty = same-origin only; never use `*` with open API). |
| `MUSTER_STATUS_ENABLED` | `true` | Poll vendor status feeds declared by integrations. |
| `MUSTER_STATUS_INTERVAL_SECONDS` | `300` | How often the status loop checks for updates. |
| `MUSTER_STATUS_MIN_INTERVAL_SECONDS` | `300` | Minimum seconds between live fetches per vendor. |
| `MUSTER_STATUS_TIMEOUT_SECONDS` | `10` | HTTP timeout per status feed request. |
| `MUSTER_PORT` | `8080` | HTTP listen port (`PORT` is also honoured). |
| `MUSTER_FRONTEND_DIR` | `frontend/dist` | Path to built dashboard assets (`/` redirects to `/tests` when present; legacy `/ui/*` redirects `308`). |
| `MUSTER_SECRET_KEY` | empty | Fernet key(s) for encrypting integration secrets saved in the dashboard. |
| `MUSTER_SECRET_FILE_DIR` | empty | Allowed directory for `file:` secret references saved in the dashboard (empty = disabled). |
| `MUSTER_CONNECTOR_STALE_MINUTES` | `60` | Minutes without a successful read before raising a stale-integration root cause. |
| `MUSTER_VENDOR_BUDGETS` | empty | Per-vendor request budgets per minute (e.g. `okta=120,slack=20`); `0` disables throttling. |
| `MUSTER_ALLOW_PRIVATE_DESTINATIONS` | `false` | Allow integration endpoints resolving to private IPs (`MUSTER_ENV=dev` also allows this). |
| `MUSTER_CUSTOM_CHECKS_DIR` | empty | Directory of custom OPA/Rego (`.rego`) test files loaded on sync (see [tests.md](tests.md)). |

## Integration settings

These variables configure the four built-in integrations via environment variables. **Settings › Integrations** shows only connection credentials and identifiers; all capabilities default to enabled, and you can turn individual checks on or off on the **Tests** page (see [integrations.md](integrations.md) and [permissions.md](permissions.md) for required scopes and roles):

| Variable | Default | Integration / Description |
| --- | --- | --- |
| `MUSTER_OKTA_ORG_URL` | empty | **Okta:** Org base URL (e.g. `https://acme.okta.com`). |
| `MUSTER_OKTA_TOKEN` | empty | **Okta:** SSWS API token (alternative to OAuth Service App). |
| `MUSTER_OKTA_CLIENT_ID` | empty | **Okta:** OAuth 2.0 API Service App client ID. |
| `MUSTER_OKTA_KEY_ID` | empty | **Okta:** Optional Service App JWK key ID (`kid`). |
| `MUSTER_OKTA_PRIVATE_KEY` | empty | **Okta:** Service App private key (PEM). |
| `MUSTER_OKTA_PUSH_APP_ID` | empty | **Okta:** Single Group Push app ID (when pushing one app). |
| `MUSTER_OKTA_PUSH_APPS` | empty | **Okta:** Per-app Group Push map (e.g. `workspace=0oa1,slack=0oa2`). |
| `MUSTER_OKTA_TERMINATION_ATTRIBUTE` | `terminationDate` | **Okta:** Profile attribute holding each user's HR end date. |
| `MUSTER_GOOGLE_SERVICE_ACCOUNT_FILE` | empty | **Workspace & GCP:** Path to Google service account JSON key file. |
| `MUSTER_GOOGLE_SERVICE_ACCOUNT_JSON` | empty | **Workspace & GCP:** Inline Google service account JSON key. |
| `MUSTER_GOOGLE_WORKSPACE_DOMAIN` | empty | **Workspace:** Primary Google Workspace domain. |
| `MUSTER_GOOGLE_ORGANIZATION` | empty | **Workspace & GCP:** Optional Google Cloud organization ID override for multi-org setups (auto-discovered from the service account by default for Cloud Logging admin events, WIF pools, and Cloud Asset IAM scans). |
| `MUSTER_GOOGLE_GROUP_SETTINGS` | `false` | **Workspace:** Read group self-join and external-member settings (`apps.groups.settings`). |
| `MUSTER_GOOGLE_RESIDUAL` | `true` | **Workspace:** Read leaver OAuth tokens and app passwords (`admin.directory.user.security`). |
| `MUSTER_GOOGLE_GMAIL_DELEGATION` | `true` | **Workspace:** Read Gmail mailbox delegates (`gmail.readonly`, requires delegation). |
| `MUSTER_GOOGLE_CALENDAR_DELEGATION` | `true` | **Workspace:** Read Calendar delegation ACLs (`calendar.readonly`, requires delegation). |
| `MUSTER_GOOGLE_LICENSING` | `true` | **Workspace:** Read license assignments (`apps.licensing`, read+write scope used read-only). |
| `MUSTER_GOOGLE_DRIVE_AUDIT` | `true` | **Workspace:** Audit Shared Drive direct permissions (`drive.metadata.readonly`). |
| `MUSTER_GOOGLE_OKTA_API_ADMIN` | empty | **Workspace:** Email of Okta's Workspace API admin to distinguish push vs. manual changes. |
| `MUSTER_GOOGLE_OAUTH_ALLOWLIST` | empty | **Workspace:** Comma-separated approved OAuth client IDs for wide-scope OAuth checks. |
| `MUSTER_GOOGLE_GROUP_ADMIN_ROLES` | `true` | **Workspace:** Evaluate group-based Workspace admin roles. |
| `MUSTER_GCP_EFFECTIVE_ACCESS` | `true` | **GCP:** Enable Policy Troubleshooter effective-access checks (`cloud-platform` scope). |
| `MUSTER_GCP_BIGQUERY_AUDIT` | `true` | **GCP:** Audit BigQuery dataset ACLs, GCS bucket IAM policies, and HMAC keys. |
| `MUSTER_SLACK_TOKEN` | empty | **Slack:** Bot token (`users:read`, `users:read.email`; add `usergroups:read` for `path: usergroup`). |
| `MUSTER_SLACK_SCIM_TOKEN` | empty | **Slack:** Optional SCIM bearer token for IdP-synced groups (`path: group`). |
| `MUSTER_SLACK_ADMIN_TOKEN` | empty | **Slack:** Optional workspace admin user token (`admin` scope) for `app_owner_left` checks. |

## CLI settings

| Variable | Default | Description |
| --- | --- | --- |
| `MUSTER_URL` | `http://127.0.0.1:8080` | Target Muster URL for `muster diff`. |
| `MUSTER_TOKEN` | empty | Bearer token for `muster diff` (falls back to `MUSTER_API_TOKEN`). |
| `MUSTER_API_TOKEN` | empty | Bearer token for `python -m muster.spec_preview --api` (and fallback for `muster diff`). |

## Mounted secret files (`_FILE`)

`MUSTER_DATABASE_URL`, `MUSTER_API_TOKENS`, `MUSTER_BOOTSTRAP_ADMIN_PASSWORD`, `MUSTER_SECRET_KEY`, and integration secrets (such as `MUSTER_OKTA_TOKEN`, `MUSTER_OKTA_PRIVATE_KEY`, `MUSTER_SLACK_TOKEN`, `MUSTER_SLACK_SCIM_TOKEN`, `MUSTER_SLACK_ADMIN_TOKEN`, and `MUSTER_GOOGLE_SERVICE_ACCOUNT_JSON`) also accept a `_FILE` suffix pointing to a mounted file.

When set, the `_FILE` path takes precedence over the inline environment variable, and an unreadable file fails startup immediately rather than running with a missing secret.
