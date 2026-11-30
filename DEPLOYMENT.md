# Deploying Muster

The supported production deployment path for Muster Core is **Docker Compose**
(or any OCI container runtime such as Cloud Run, ECS/Fargate, or Azure
Container Apps) running the multi-arch image `ghcr.io/zaxounette/muster`
(`linux/amd64` and `linux/arm64`).

## What every deployment needs

- **PostgreSQL 14+.** SQLite is for development only. The URL is
  `postgresql+psycopg://user:password@host:5432/baseline`.
- **A baseline spec** (`spec.yaml`). It is imported once as version 1, then
  edited in the product (Settings › Baselines). Do not run production on the
  example spec in the image.
- **A secret key** for connector secrets pasted in the dashboard
  (`MUSTER_SECRET_KEY`, a Fernet key):

  ```bash
  python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
  ```

  Without it, the dashboard stores only references (`env:MUSTER_CONNECTOR_<NAME>`,
  `file:/run/secrets/<name>`). Keep a copy: a lost key makes the stored
  secrets unreadable (paste them again).
- **TLS in front of the API** (reverse proxy or load balancer). Session cookies
  are `Secure`.
- **The client address behind a proxy.** Muster never reads
  `X-Forwarded-For` itself (any client can set it). Set
  `FORWARDED_ALLOW_IPS` to the proxy's address or range; uvicorn then takes the
  client address from that proxy only. Without it, audit records and sign-in
  limits see the proxy's address.

Production defaults: `MUSTER_CONNECTORS=none` (no demo tenant; connectors are
added in Settings › Connections), `MUSTER_AUTH_MODE=team`, no synthetic history.
Until a directory connector (Okta) works, the worker waits and logs why.

## Processes

| Process | `MUSTER_MODE` | Notes |
| --- | --- | --- |
| API | `api` | HTTP only. Scale freely. `/healthz` (process), `/readyz` (database reachable and schema at head). |
| Worker | `worker` | Scheduler and reads, no HTTP. Run a single worker replica. On SIGTERM it stops scheduling and finishes the pass in progress. |
| Migrations | (job) | `alembic -c /app/alembic.ini upgrade head`, once per release, before starting the new containers. Set `MUSTER_RUN_MIGRATIONS=false` on the API and the worker. |

A worker that stops reading shows in the dashboard as a connector root cause
("no successful read"). When no process runs at all, nothing inside the
product can say so: monitor `/readyz` and the worker container from outside.

## Docker Compose

```bash
mkdir -p secrets
# Create db_password.txt, database_url.txt, api_tokens.txt, secret_key.txt
cp /path/to/your/spec.yaml ./spec.yaml
docker compose -f deploy/compose.production.yaml up -d
```

Pin the image with `MUSTER_IMAGE=ghcr.io/zaxounette/muster:<version>`
(or `@sha256:<digest>`). Put a reverse proxy (Caddy, Traefik, or nginx) in
front of port 8080 for TLS.

## Upgrades

Run `docker compose -f deploy/compose.production.yaml pull && docker compose -f deploy/compose.production.yaml up -d`.
The one-shot `migrate` service runs `alembic upgrade head` before the API and
worker start; the API becomes ready only when the schema is at head. Read the
release notes before a major version. Schema downgrades are not automatic:
restore from backup if a migration must be undone.

## Key rotation

`MUSTER_SECRET_KEY` takes several comma-separated keys: the first encrypts,
every key decrypts. To rotate: put the new key first and keep the old one, run
`python -m muster.admin rotate-secrets` (it re-encrypts every stored secret
with the first key and stops with an error if a secret opens with no listed
key), then remove the old key.

## Backups

Back up PostgreSQL (history, findings, spec versions, audit log, and encrypted
connector secrets). Keep the secret key with the backup policy, stored
separately from the database dump.

## Release artifacts

A `v*` tag publishes:

- the multi-arch image to `ghcr.io/zaxounette/muster` with SBOM and SLSA
  provenance attestations;
- a **keyless Sigstore** cosign signature signed via GitHub Actions OIDC.
  Verify a release image with:

  ```bash
  cosign verify \
    --certificate-identity-regexp "^https://github\.com/Zaxounette/muster/\.github/workflows/ci\.yml@refs/tags/v" \
    --certificate-oidc-issuer "https://token.actions.githubusercontent.com" \
    ghcr.io/zaxounette/muster:<version>
  ```
