# Configuration

Every setting is `MUSTER_`-prefixed; see [`.env.example`](../.env.example). Any
`MUSTER_<NAME>` variable that is not a core setting is passed through to the
plugin that declares it.

## Settings

| Variable | Default | Notes |
| --- | --- | --- |
| `MUSTER_ENV` | `production` | `dev` for local development only: allows private outbound destinations (no SSRF guard) and turns off the insecure-cookie warning; Muster warns at every start with `dev` |
| `MUSTER_LOG_LEVEL` | `INFO` | Python logging level |
| `MUSTER_MODE` | `all` | `all`, `api` (no pollers), or `worker` (no HTTP) |
| `MUSTER_RUN_MIGRATIONS` | `true` | `false` when Alembic runs as a separate job |
| `MUSTER_DATABASE_URL` | `sqlite+pysqlite:///./baseline.db` | PostgreSQL: `postgresql+psycopg://...` |
| `MUSTER_SPEC_PATH` | `specs/acme.yaml` | Baseline declaration (imported once as version 1) |
| `MUSTER_TENANT` | `7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e` | Canonical lowercase UUID v4 tenant filter on API reads; must match the spec's `tenant` |
| `MUSTER_LEAVER_WATCH_DAYS` | `30` | How long after leaving a person's access is still checked |
| `MUSTER_MOVER_WATCH_DAYS` | `30` | How long a mover's proven removal stays watched |
| `MUSTER_DEMO_DATA_LIFECYCLE` | `true` | Demo tenant only: include the scripted leavers and movers |
| `MUSTER_HIRE_DATE_ATTRIBUTE` | `hireDate` | IdP profile attribute with the hire date |
| `MUSTER_USAGE_DAYS` | `90` | A grant not used for this many days gets an `unused_grant` finding |
| `MUSTER_SERVICE_CREDENTIAL_DORMANT_DAYS` | `90` | Threshold in days for dormant service credentials |
| `MUSTER_SERVICE_CREDENTIAL_MAX_AGE_DAYS` | `180` | Threshold in days for unrotated service credentials |
| `MUSTER_API_TOKENS` | empty | Comma-separated bearer tokens; in `legacy` mode, empty means Muster refuses to start unless `MUSTER_ALLOW_OPEN_API=true` |
| `MUSTER_ALLOW_OPEN_API` | `false` | Let `legacy` mode with no token start as an open API; local demo and tests only |
| `MUSTER_AUTH_MODE` | `legacy` | `legacy` (static tokens) or `team` (local sign-in, sessions, tenant API tokens) |
| `MUSTER_API_TOKEN_ROLE` | `tenant_admin` | Role granted to a static bearer token |
| `MUSTER_DEFAULT_ROLE` | `viewer` | Default role for new accounts |
| `MUSTER_SESSION_COOKIE_SECURE` | `true` | Set `false` only for plain-HTTP local development |
| `MUSTER_SESSION_IDLE_MINUTES` | `480` | Idle session timeout; activity touches the session |
| `MUSTER_SESSION_ABSOLUTE_MINUTES` | `10080` | Hard session lifetime (7 days) |
| `MUSTER_BOOTSTRAP_ADMIN_EMAIL` | empty | One-shot first-boot admin on an empty database |
| `MUSTER_BOOTSTRAP_ADMIN_PASSWORD` | empty | Password for the one-shot admin |
| `MUSTER_SCHEDULER_ENABLED` | `true` | Set `false` for tests |
| `MUSTER_RUN_ON_STARTUP` | `true` | Run one full pass at boot |
| `MUSTER_TIER_FAST_SECONDS` | `300` | App/push tier; `0` disables |
| `MUSTER_TIER_MEDIUM_SECONDS` | `900` | IAM/federation tier; `0` disables |
| `MUSTER_TIER_FULL_SECONDS` | `3600` | Full tier and SLA backstop; `0` disables |
| `MUSTER_HISTORY_RETENTION_DAYS` | `0` | Prune closed history periods older than this; `0` keeps all |
| `MUSTER_SYNTHETIC_HISTORY` | `true` | Demo tenant only: back-fill labelled, scripted history at startup |
| `MUSTER_CONNECTORS` | `none` | Preset: `none`, `demo_data`, or `live` (used when `MUSTER_PLUGINS` is empty) |
| `MUSTER_PLUGINS` | empty | Comma-separated plugin ids, e.g. `okta,workspace,gcp,slack` |
| `MUSTER_SLACK_TOKEN` | empty | Slack bot token: `users:read`, `users:read.email`; add `usergroups:read` for `path: usergroup` |
| `MUSTER_SLACK_SCIM_TOKEN` | empty | Optional Slack SCIM token for IdP group membership |
| `MUSTER_CORS_ORIGINS` | empty | Comma-separated origins allowed to call the API from a browser; empty means same-origin only. Never `*` with open API |
| `MUSTER_STATUS_ENABLED` | `true` | Poll plugin-declared vendor status sources |
| `MUSTER_STATUS_INTERVAL_SECONDS` | `300` | How often the status loop wakes |
| `MUSTER_STATUS_MIN_INTERVAL_SECONDS` | `300` | Hard minimum between real fetches per app |
| `MUSTER_STATUS_TIMEOUT_SECONDS` | `10` | Per-source HTTP timeout |
| `MUSTER_PORT` | `8080` | Container listen port (`PORT` is also honoured) |
| `MUSTER_FRONTEND_DIR` | `frontend/dist` | Built dashboard; `/` redirects to `/ui/` when present |
| `MUSTER_SECRET_KEY` | empty | Fernet key(s) for connector secrets pasted in the dashboard |
| `MUSTER_SECRET_FILE_DIR` | empty | Allowed directory for `file:` secret references; empty = off |
| `MUSTER_CONNECTOR_STALE_MINUTES` | `60` | No successful read for this long creates a connector root cause |
| `MUSTER_GOOGLE_ORGANIZATION` | empty | Google Cloud organization id, read by both Google plugins: Workspace admin changes from Cloud Logging (needs Google Cloud sharing on and `roles/logging.viewer` on the org), and workforce pool state/session length |
| `MUSTER_GOOGLE_GROUP_SETTINGS` | `false` | Read who can join each baseline Google group and whether it allows external members; needs `apps.groups.settings` (connector only reads) |
| `MUSTER_VENDOR_BUDGETS` | empty | Requests per minute per vendor for this server (e.g. `okta=120,slack=20`); unset vendors keep connector defaults; `0` disables the budget |
| `MUSTER_ALLOW_PRIVATE_DESTINATIONS` | `false` | Allow connector addresses that resolve to private addresses (`MUSTER_ENV=dev` also allows them) |

## Secret files

`MUSTER_DATABASE_URL`, `MUSTER_API_TOKENS`, `MUSTER_BOOTSTRAP_ADMIN_PASSWORD`,
`MUSTER_SECRET_KEY`, and plugin secret variables (such as `MUSTER_OKTA_TOKEN`,
`MUSTER_SLACK_TOKEN`, `MUSTER_SLACK_SCIM_TOKEN`, and
`MUSTER_GOOGLE_SERVICE_ACCOUNT_JSON`) also accept a `_FILE` variant pointing at
a mounted file. The file wins over the plain environment value, and an
unreadable path fails startup rather than silently running without the secret.
