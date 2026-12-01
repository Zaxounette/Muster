# Deploying Muster

Muster is designed to be configured in the UI. To deploy it, you only need a PostgreSQL database and three environment variables—then you add integration credentials, edit baselines, and manage API tokens from **Settings**.

For a local demo with synthetic data, see [README.md](README.md).

## Minimal production setup

Start the multi-arch image `ghcr.io/zaxounette/muster:<version>` (`linux/amd64` and `linux/arm64`) with PostgreSQL 14+ and three environment variables:

| Variable | Value |
| --- | --- |
| `MUSTER_DATABASE_URL` | `postgresql+psycopg://user:password@host:5432/muster` |
| `MUSTER_SECRET_KEY` | Fernet key for encrypting integration secrets saved in the UI (generate with `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`) |
| `MUSTER_AUTH_MODE` | `team` (enables sign-in, cookie sessions, and UI-managed API tokens) |

Then:

1. **Create your first admin user:**

   ```bash
   docker exec -it <container> python -m muster.admin create-user --email ops@example.com --role tenant_admin
   ```

2. **Put HTTPS in front of port `8080`** (Caddy, Traefik, nginx, or your cloud load balancer). Session cookies default to `Secure`.
3. **Finish setup in the UI** at `https://<your-host>/ui/`:
   - Add Okta, Google Workspace, GCP, or Slack in **Settings › Integrations**.
   - Edit and publish your YAML baselines in **Settings › Baselines**.

Back up PostgreSQL and keep a separate copy of `MUSTER_SECRET_KEY` (if you lose the key, stored integration secrets must be re-entered).

## Production Docker Compose

If you want a hardened single-VM setup out of the box (separate API and worker containers, one-shot migration job, mounted `*_FILE` secrets), use `deploy/compose.production.yaml`.

Because Compose resolves relative paths from `deploy/compose.production.yaml`, place your spec at `deploy/spec.yaml` and your secret files under `deploy/secrets/` (all commands below run from the repository root):

```bash
mkdir -p deploy/secrets
cp specs/acme.yaml deploy/spec.yaml          # edit with your tenant UUID and baselines

# Generate a strong database password, Fernet secret key, and optional static API token
openssl rand -hex 24 > deploy/secrets/db_password.txt
printf 'postgresql+psycopg://baseline:%s@db:5432/baseline\n' "$(cat deploy/secrets/db_password.txt)" \
  > deploy/secrets/database_url.txt
python3 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())" \
  > deploy/secrets/secret_key.txt
openssl rand -hex 32 > deploy/secrets/api_tokens.txt   # required file; static token for machine callers
chmod 600 deploy/secrets/*.txt

docker compose -f deploy/compose.production.yaml up -d
```

Then create your first admin user in the running API container:

```bash
docker compose -f deploy/compose.production.yaml exec api \
  python -m muster.admin create-user --email ops@example.com --role tenant_admin
```

Note that `deploy/compose.production.yaml` configures PostgreSQL with `POSTGRES_USER=baseline` and `POSTGRES_DB=baseline`, matching `deploy/secrets/database_url.txt` above. Pin the image with `MUSTER_IMAGE=ghcr.io/zaxounette/muster:<version>` (or `@sha256:<digest>`), and put a TLS-terminating reverse proxy in front of `127.0.0.1:8080`.

## Scaling and optional settings

By default (`MUSTER_MODE=all`), one container serves the HTTP API/UI, applies Alembic migrations at startup, and runs background syncs. You only need the options below if you scale out or run on serverless containers:

- **Split API and worker:** Run stateless web replicas with `MUSTER_MODE=api` and a background sync service with `MUSTER_MODE=worker` (`replicas: 1` by default; additional worker replicas act as hot standbys via a PostgreSQL advisory lock so scheduled reads never duplicate). Run `alembic -c /app/alembic.ini upgrade head` once per release and set `MUSTER_RUN_MIGRATIONS=false` on the API and worker. In `deploy/compose.production.yaml`, scaling `api` beyond 1 replica requires removing its `127.0.0.1:8080:8080` host port binding and routing traffic through a reverse proxy on the Docker network.
- **Cloud runtimes:** Works unchanged on Cloud Run (`MUSTER_PORT` and `$PORT` are honoured), GKE, ECS/Fargate, and Azure Container Apps. On request-driven runtimes like Cloud Run, use `MUSTER_MODE=api` for the web service and a separate single-replica `MUSTER_MODE=worker` service.
- **Health checks:** `/healthz` checks the process; `/readyz` returns `503` until PostgreSQL is reachable and migrations are at head. The `worker` service does not serve HTTP (`healthcheck: { disable: true }` in `deploy/compose.production.yaml`).
- **Secret files:** Every secret variable also accepts a `*_FILE` variant pointing to a mounted file (e.g., `MUSTER_SECRET_KEY_FILE`).
- **Reverse proxy client IPs:** The container image passes `--proxy-headers` to `uvicorn`. Set `FORWARDED_ALLOW_IPS` to your reverse proxy's IP or CIDR so audit logs and sign-in rate limits record the real client IP instead of the proxy's address.
- **Key rotation:** Set `MUSTER_SECRET_KEY` to `<new_key>,<old_key>`, run `python -m muster.admin rotate-secrets`, then remove `<old_key>`.
- **Sync cadence & other settings:** Defaults are `fast` (`300s`), `medium` (`900s`), and `full` (`3600s`). See [docs/configuration.md](docs/configuration.md) for all optional settings.

## Upgrading

1. Back up PostgreSQL before upgrading.
2. Bump `MUSTER_IMAGE` to the new release tag (or digest) and pull the image:

   ```bash
   MUSTER_IMAGE=ghcr.io/zaxounette/muster:<new-version> \
     docker compose -f deploy/compose.production.yaml pull
   ```

3. Restart the stack. The `migrate` one-shot service runs `alembic upgrade head` before `api` and `worker` start:

   ```bash
   MUSTER_IMAGE=ghcr.io/zaxounette/muster:<new-version> \
     docker compose -f deploy/compose.production.yaml up -d
   ```

4. Verify readiness via `curl -fsS http://127.0.0.1:8080/readyz`.

## Troubleshooting

- **`/readyz` returns `503`:** PostgreSQL is unreachable or migrations are behind head. Check `docker compose -f deploy/compose.production.yaml logs migrate` and verify `deploy/secrets/database_url.txt` matches `POSTGRES_USER` (`baseline`), `POSTGRES_DB` (`baseline`), and `deploy/secrets/db_password.txt`.
- **Login loop or missing session cookie:** `MUSTER_SESSION_COOKIE_SECURE` defaults to `true`, so browsers will not send the session cookie over plain HTTP. Terminate TLS in front of port `8080` (or set `MUSTER_SESSION_COOKIE_SECURE=false` only for plain-HTTP local testing).
- **Startup fails with `OpenApiRefused`:** In `legacy` mode, `MUSTER_API_TOKENS` (or `MUSTER_API_TOKENS_FILE`) must be non-empty. Switch to `MUSTER_AUTH_MODE=team` for production.
- **Wrong client IP in audit logs:** Set `FORWARDED_ALLOW_IPS` to your reverse proxy's IP/CIDR (for example `127.0.0.1` or `172.16.0.0/12`).
- **Stored integration secrets cannot be decrypted:** Ensure `MUSTER_SECRET_KEY` (or `deploy/secrets/secret_key.txt`) matches the key used when the integration was saved. If lost, generate a new key and re-save integration secrets in **Settings › Integrations**.

## Verifying release images

Tagged releases (`v*`) publish `ghcr.io/zaxounette/muster:<version>` with an SPDX SBOM, SLSA provenance, and a keyless Sigstore cosign signature:

```bash
cosign verify \
  --certificate-identity-regexp "^https://github\.com/Zaxounette/muster/\.github/workflows/ci\.yml@refs/tags/v" \
  --certificate-oidc-issuer "https://token.actions.githubusercontent.com" \
  ghcr.io/zaxounette/muster:<version>
```
