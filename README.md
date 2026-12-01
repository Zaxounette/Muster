# Muster

**Muster** is a read-only IAM visibility monitor that proves each user's
baseline ("birthright") access arrives, changes, and goes, end to end, and
shows which hop broke when it does not.

```
HR attribute → identity provider profile → rule → group → push / provisioning → app state
```

You declare baselines ("everyone in Engineering gets these groups and roles");
Muster reads Okta, Google Workspace, Google Cloud, and Slack, compares what it
finds with what the baselines expect, and reports each break and risk check
with its root cause, its SLA, and the exact vendor response as proof. It never
writes to a vendor and never needs a premium vendor plan.

- **Read-only IAM visibility:** tracks active (joiner), mover, and leaver
  access chains alongside configuration and identity risk checks.
- **Integrations:** built-in read-only plugins for Okta, Google Workspace, Google
  Cloud, and Slack, plus an entry-point plugin contract for custom tools.
- **Baselines:** YAML specs with CEL `when` rules, versioned in the database,
  with dry-run spec previews and persona unit tests for CI.
- **Authentication & API tokens:** static bearer tokens (`MUSTER_API_TOKENS`)
  or local admin sign-in with server-side sessions and tenant API tokens.
- **Stack:** Python 3.12 + FastAPI backend (`src/muster/`), Alembic migrations
  (PostgreSQL in production, SQLite for local development), and a React + Vite
  + TypeScript dashboard (`frontend/`) served at `/ui/`.
- **License:** Apache 2.0 ([LICENSE](LICENSE)).

![Muster root-cause access chain](docs/screenshots/root-cause-flow.png)

<details>
<summary>More screenshots</summary>

**Tests** — continuous access and configuration checks across connected tools:

![Muster Tests overview](docs/screenshots/tests.png)

**Baselines** — declare who gets what access, preview changes, and publish versions:

![Muster Baselines settings](docs/screenshots/baselines.png)

**Reports** — proof strength by app and actionable coverage improvements:

![Muster Reports proof strength](docs/screenshots/reports.png)

</details>

## Documentation

| Topic | Document |
| --- | --- |
| How it works: chains, access and issues, lifecycles, root causes, proof strength, history | [docs/concepts.md](docs/concepts.md) |
| Catalog of all access, identity, and configuration tests | [docs/tests.md](docs/tests.md) |
| Baselines, spec preview, and user pages | [docs/workflows.md](docs/workflows.md) |
| Integrations: plugins, setup per vendor, scopes and roles | [docs/integrations.md](docs/integrations.md) |
| Minimal read-only permissions per vendor | [docs/permissions.md](docs/permissions.md) |
| Sign-in and API tokens | [docs/auth.md](docs/auth.md) |
| Every environment setting | [docs/configuration.md](docs/configuration.md) |
| Containers, deployment, scaling, and releases | [DEPLOYMENT.md](DEPLOYMENT.md) |
| The REST API | [docs/api.md](docs/api.md), and `/docs` on a running server |
| Contributing and local development | [CONTRIBUTING.md](CONTRIBUTING.md) |
| Security policy and vulnerability reporting | [SECURITY.md](SECURITY.md) |

## Quick start (demo data, no credentials)

Requires Python 3.12+ and Node 24+.

```bash
python -m venv .venv
. .venv/bin/activate            # Windows: .venv\Scripts\activate
python -m pip install --require-hashes -r requirements/build.txt
python -m pip install --require-hashes --no-deps -r requirements/dev.txt
python -m pip install --no-deps --no-build-isolation -e .
cd frontend && npm ci && npm run build && cd ..
MUSTER_ENV=dev MUSTER_CONNECTORS=demo_data MUSTER_ALLOW_OPEN_API=true uvicorn muster.main:app --port 8080
# Windows PowerShell:
# $env:MUSTER_ENV='dev'; $env:MUSTER_CONNECTORS='demo_data'; $env:MUSTER_ALLOW_OPEN_API='true'; uvicorn muster.main:app --port 8080
```

Open http://localhost:8080/ui/. `MUSTER_CONNECTORS=demo_data` loads a synthetic
tenant with scripted breaks, movers, leavers, and history; without it Muster
starts with no integrations configured. SQLite is the default local store, and
Alembic applies the schema at startup. Python dependencies are installed from
the hashed lockfiles in `requirements/` (see [requirements/README.md](requirements/README.md)).

For frontend development, run Vite alongside the API; it proxies `/api` to port 8080:

```bash
cd frontend && npm run dev      # http://localhost:5173
```

With Docker, `docker compose up --build` runs Muster with PostgreSQL and
`MUSTER_CONNECTORS=demo_data`. See [DEPLOYMENT.md](DEPLOYMENT.md) for production deployments.

## Connect real tools

Add integrations in **Settings › Integrations**, or configure them from the
environment with `MUSTER_PLUGINS=okta,workspace,gcp,slack` and each plugin's
variables. Every integration is read-only; per-vendor setup, scopes, and minimal
roles are documented in [docs/integrations.md](docs/integrations.md) and
[docs/permissions.md](docs/permissions.md).

Validate a live tenant before relying on it (read-only; reports contain no
names, emails, or tokens):

```bash
python -m muster.validate okta workspace gcp slack --out reports
```

## Sign-in and API tokens

- **`MUSTER_AUTH_MODE=legacy`** (default) protects `/api/v1` with the static
  bearer tokens in `MUSTER_API_TOKENS`. With no token, Muster refuses to start
  unless `MUSTER_ALLOW_OPEN_API=true` (local demos and tests only).
- **`MUSTER_AUTH_MODE=team`** requires an authenticated principal on every API
  call and enables local admin accounts, server-side cookie sessions, and
  tenant API tokens managed in Settings. Create the first admin with:

  ```bash
  python -m muster.admin create-user --email ops@example.com --role tenant_admin
  ```

See [docs/auth.md](docs/auth.md) for details.

## Tests and checks

```bash
python scripts/check_lock.py
mypy
ruff check src tests migrations
python -m pytest
python -m muster.spec_test specs/acme.yaml specs/acme.tests.yaml
cd frontend && npm run typecheck && npm run lint && npm run build
npx playwright install chromium && npm run e2e
```

To run the backend suite against PostgreSQL, set
`MUSTER_TEST_DATABASE_URL=postgresql+psycopg://user:pass@host:5432/muster_test`
(the suite drops and recreates that database's schema, so its name must contain
`test`).

## Layout

```
src/muster/
  main.py, api.py, api_queries.py      FastAPI app, read/write API, manual reconcile
  spec.py, specstore.py, spec_api.py   baselines: parsing, CEL `when` evaluator, versions, publish
  evaluate/                            chain walking: result, phase, proof level, lifecycles
  service/                             reconcile engine: grants, risks, findings, history, watermarks
  groups/                              root-cause grouping and group actions
  scheduler.py, worker.py              cadence tiers and standalone worker process
  connectors/                          plugin registry, contracts, vendor plugins, demo_data, YAML check catalogs
  finding_types.yaml                   core check catalog
  auth.py, security.py, tokens.py, users.py, account.py, audit.py   auth, sessions, API tokens, audit log
  status.py, outages.py, changes.py    vendor status pages, outages, change correlation
  models/, db.py                       SQLAlchemy models, engine, Alembic startup migrations
migrations/                            Alembic schema revisions
frontend/                              React + Vite dashboard; Playwright E2E tests in frontend/e2e
deploy/                                production Docker Compose and GitHub Actions spec CI examples
specs/acme.yaml                        example baselines; specs/acme.tests.yaml persona unit tests
scripts/                               lock check, CI smoke test, Slack capability check, local verify script
```

## Security notes

- Read-only toward vendors: no integration has a write path. The API changes only
  Muster's own state (issue triage, baselines, integration settings).
- Standard cryptography libraries only (`PyJWT`, `cryptography`, `argon2-cffi`)
  and the OS CSPRNG.
- Secrets are never stored in plain text and never returned to the browser.
- `MUSTER_ENV` defaults to `production`. Set `MUSTER_ENV=dev` only for local
  development (relaxes private-address outbound guards and insecure-cookie
  warnings).
- Plugins run in-process with the service's credentials. Install only pinned,
  reviewed packages.

## Known limits

**Runtime & plugins**
- One tenant per process (`MUSTER_TENANT`); the schema carries `tenant` but
  routing is single-tenant.
- No out-of-process plugin sandbox.

**Okta**
- Group rules are checked by status only; rule logic is never parsed.
- Some reads require admin roles that can also write (see [docs/permissions.md](docs/permissions.md)).

**Google Cloud**
- The federation path stops at config & logs proof (STS Data Access logs are
  not read); the group path reaches full app-level proof only with nested-group
  expansion and a resolved, unconditional binding.

**Slack**
- IdP group membership requires SCIM (Business+ or Enterprise Grid) and is
  opt-in. Without it, the seat is proven and the group claim stays unverifiable.
- Publishes only an RSS history feed, so active-incident detection is heuristic.
