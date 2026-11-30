# Sign-in and tokens

How users and machines authenticate to Muster. Settings are in [configuration.md](configuration.md).

## Authentication modes

There are two authentication modes, selected with `MUSTER_AUTH_MODE`.

**`legacy`** (default) protects `/api/v1/*` with `Authorization: Bearer <token>`,
where the token is one of the comma-separated values in `MUSTER_API_TOKENS`.
With no token, Muster **refuses to start** (modes `all` and `api`, whatever
`MUSTER_ENV` says) and logs how to fix it, unless `MUSTER_ALLOW_OPEN_API=true`:
then it starts with an open API, where anyone who reaches the port has full
access, and warns on every start. Use `MUSTER_ALLOW_OPEN_API=true` only for a
local demo or tests. The dashboard stores the bearer token in `sessionStorage`
for the tab.

**`team`** requires an authenticated principal on every API call and adds local
human sign-in:

- **Local accounts:** passwords are hashed with Argon2id (`argon2-cffi`, PHC
  format; 19 MiB, 2 passes, 1 lane, OWASP's minimum). Older scrypt hashes still
  work and upgrade to Argon2id on the next sign-in. Create and manage accounts
  with the CLI.
- **Server-side sessions:** an opaque random token in an `HttpOnly`, `Secure`,
  `SameSite=Lax` cookie (`muster_session`) and a readable `muster_csrf` cookie
  for the double-submit CSRF check. Only SHA-256 hashes of both values are
  stored. Idle and absolute lifetimes are configurable; revoking a session in
  the account drawer takes effect on the next request.
- **API tokens** for scripts and CI, managed in Settings › API tokens. Tokens
  belong to the tenant and keep working when their creator is disabled. The
  secret is shown once on creation or rotation, and only its SHA-256 hash is
  stored.
- **Static bearer tokens** (`MUSTER_API_TOKENS`) remain supported for machine
  callers and CI.

CSRF is required only for cookie-authenticated writes; bearer credentials are
never sent automatically by a browser. `/healthz`, `/readyz`, `/`, and
`/api/v1/auth/config` stay unauthenticated so probes and the login screen work.

## Creating and managing local users

Create the first account on a fresh database with either the bootstrap variables
(`MUSTER_BOOTSTRAP_ADMIN_EMAIL` / `MUSTER_BOOTSTRAP_ADMIN_PASSWORD`, used once
and only when no users exist) or the CLI:

```bash
python -m muster.admin create-user --email ops@example.com \
  --role tenant_admin --name "Ops Lead"
python -m muster.admin list-users
python -m muster.admin disable --email former@example.com
```

Set `MUSTER_SESSION_COOKIE_SECURE=false` only for plain-HTTP local development.
Production deployments should terminate TLS in front of the app and keep the
default `true`.

## Security protections

- **Browser guards:** every response except the API docs pages has a
  Content-Security-Policy (`script-src 'self'`, no plugins, no framing), with
  `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, and
  `Referrer-Policy: no-referrer`. Cross-origin reads are off unless
  `MUSTER_CORS_ORIGINS` names the allowed origins (the dashboard is
  same-origin). Links from vendor status feeds are shown only when they use
  `http(s)`.
- **CSV safety:** CSV helpers run through `csvsafe.writer`, so vendor strings
  such as `=HYPERLINK(...)` cannot execute as spreadsheet formulas.
- **Sign-in rate limits:** 8 failed sign-ins in 5 minutes for one account from
  one address, and 30 for one account from any address (in-process counters).
- **CSRF:** applies to every cookie-authenticated write, including session
  revocation. An API token cannot mint another API token.
- **Client address:** audit records and sessions use the connection's peer.
  Behind a reverse proxy, set `FORWARDED_ALLOW_IPS` to the proxy's address
  (see [DEPLOYMENT.md](../DEPLOYMENT.md)); `X-Forwarded-For` from untrusted
  clients is ignored.
- **Connector secrets:** `env:` references must name `MUSTER_CONNECTOR_<NAME>`
  or the connector's own `MUSTER_` setting; a key file path saved in the
  dashboard (`*_file`) must be under `MUSTER_SECRET_FILE_DIR`; changing a
  connector's URL (`*_url`) requires resupplying its credentials in the same
  save so a stored secret is never sent to a new host.
- **Outbound destinations:** connector addresses must resolve to public
  addresses. `MUSTER_ALLOW_PRIVATE_DESTINATIONS=true` allows an internal
  endpoint on purpose (`MUSTER_ENV=dev` also allows it). Connector requests
  connect only to the IP address that Muster resolved and validated for that
  connection (`outbound.PinnedBackend`), preventing DNS rebinding while still
  verifying TLS certificates against the hostname. With an egress proxy
  (`HTTPS_PROXY`), configure the proxy to refuse internal addresses.
