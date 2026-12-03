# Sign-in and API tokens

How users and automation authenticate to Muster. For all environment variables, see [configuration.md](configuration.md).

## Authentication modes

Select an authentication mode with `MUSTER_AUTH_MODE`:

- **`legacy` (default):** Protects `/api/v1/*` with `Authorization: Bearer <token>`, matched against the comma-separated values in `MUSTER_API_TOKENS`. If no token is configured, Muster refuses to start (in `all` and `api` modes) unless you explicitly set `MUSTER_ALLOW_OPEN_API=true` for local demos or tests. The dashboard stores your pasted bearer token in `sessionStorage` for the browser tab.
- **`team`:** Requires an authenticated principal on every API call and enables local user accounts, server-side cookie sessions, and tenant-wide API tokens:
  - **Tenant API tokens:** Managed in **Settings › API tokens** for scripts and CI. Tokens belong to the tenant (so they keep working even if their creator is disabled). Secrets are shown once on creation or rotation and stored only as SHA-256 hashes.
  - **Static bearer tokens:** `MUSTER_API_TOKENS` still works alongside `team` mode for machine callers.

CSRF checks apply only to cookie-authenticated writes (`X-CSRF-Token`). The following endpoints remain unauthenticated so health probes, the dashboard bundle, API docs, and sign-in work:

- `GET /healthz`, `GET /readyz`
- `GET /`, `GET /tests`, `GET /assets/*` (static frontend assets; legacy `/ui/*` redirects `308`)
- `GET /docs`, `GET /redoc`, `GET /openapi.json`
- `GET /api/v1/auth/config`, `POST /api/v1/auth/login`

## Roles and permissions (RBAC)

Routes check fine-grained **permission atoms** rather than role names. Muster ships with 6 built-in roles built from 14 permission atoms:

| Role | Permission atoms |
| --- | --- |
| `viewer` | `findings:read`, `spec:read` |
| `responder` | `viewer` + `findings:write` |
| `operator` | `responder` + `reconcile:run`, `exports:read` |
| `auditor` | `viewer` + `audit:read`, `exports:read`, `users:read` |
| `connector_admin` | `viewer` + `connectors:read`, `connectors:test`, `connectors:write` |
| `tenant_admin` | All 14 permission atoms |

### Permission atoms

| Atom | Grants access to |
| --- | --- |
| `findings:read` | Overview, chains, grants, risks, findings, groups, people, coverage, leavers, movers, changes, incidents, setup |
| `findings:write` | Acknowledge, mute, assign, reopen findings/groups; manage remediation links |
| `spec:read` | Read live spec, spec versions, baselines, attributes, and run previews |
| `spec:write` | Publish/restore specs, edit/delete baselines, refresh attributes |
| `reconcile:run` | Trigger manual sync runs (`POST /api/v1/reconcile`) |
| `exports:read` | Export reports and data |
| `audit:read` | Read the audit log (`GET /api/v1/audit`) |
| `connectors:read` | View integration inventory, health, and mappings |
| `connectors:test` | Run read-only integration test reads |
| `connectors:write` | Save integration configuration and encrypted secrets |
| `users:read` | List tenant user accounts |
| `users:write` | Change user roles, disable/enable accounts, revoke user sessions |
| `settings:write` | Enable/disable checks and update tenant setup state |
| `api_tokens:write` | Create, rotate, and revoke tenant-wide API tokens |

No user or token can grant a role or permission atom that they do not hold themselves.

## Creating and managing local users (`muster.admin`)

On a fresh database in `team` mode, create your first admin with either `MUSTER_BOOTSTRAP_ADMIN_EMAIL` / `MUSTER_BOOTSTRAP_ADMIN_PASSWORD` (used once when no users exist) or the `python -m muster.admin` CLI. Pass `--password` to stay non-interactive; otherwise the CLI prompts twice without echoing.

| Subcommand | Purpose |
| --- | --- |
| `create-user --email EMAIL [--role ROLE] [--name NAME] [--password PW]` | Create a local account (default role: `viewer`) |
| `list-users` | List all accounts in the current tenant with role, status, and last login |
| `set-role --email EMAIL --role ROLE` | Change an account's role |
| `set-password --email EMAIL [--password PW]` | Reset a local account's password |
| `disable --email EMAIL` | Disable a user account |
| `disable --email EMAIL --enable` | Re-enable a previously disabled user account |
| `bootstrap [--email EMAIL] [--password PW]` | Create the first `tenant_admin` from `MUSTER_BOOTSTRAP_ADMIN_*` when no users exist |
| `rotate-secrets` | Re-encrypt stored integration secrets with the first key in `MUSTER_SECRET_KEY` |

Examples:

```bash
python -m muster.admin create-user --email ops@example.com --role tenant_admin --name "Ops Lead"
python -m muster.admin list-users
python -m muster.admin set-role --email analyst@example.com --role auditor
python -m muster.admin set-password --email analyst@example.com
python -m muster.admin disable --email former@example.com
python -m muster.admin disable --email former@example.com --enable
python -m muster.admin bootstrap --email ops@example.com
python -m muster.admin rotate-secrets
```

Keep `MUSTER_SESSION_COOKIE_SECURE=true` in production behind TLS. Set it to `false` only for plain-HTTP local development.
