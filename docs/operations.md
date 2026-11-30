# Running Muster in production

Containers, deployment, scaling, and releases. Quick start: [README.md](../README.md).

## Containers

```bash
docker build -t muster .
docker run --rm -p 8080:8080 -e MUSTER_CONNECTORS=demo_data -e MUSTER_ALLOW_OPEN_API=true muster
```

Without a sign-in setting the image refuses to start: set `MUSTER_API_TOKENS`
or `MUSTER_AUTH_MODE=team`, or, for a local demo only,
`MUSTER_ALLOW_OPEN_API=true` as above. `MUSTER_ENV` defaults to `production`;
add `-e MUSTER_ENV=dev` only for local development, where outbound requests may
reach private addresses.

With PostgreSQL:

```bash
docker compose up --build
```

The image runs as a non-root user (`uid 10001`), honours `$PORT` (Cloud Run),
applies migrations on boot, and exposes `/healthz` and `/readyz`. The dashboard
is built in a Node stage and copied in as static files, so the runtime image
has no Node toolchain; open http://localhost:8080/ui/.

For a split deployment, set `MUSTER_MODE`:

- `all` (default): one process serves HTTP and runs the tier loops.
- `api`: serves HTTP only; no scheduler, startup polls, or vendor credentials.
- `worker`: scheduler only; run `python -m muster.worker` (the image already
  branches on `MUSTER_MODE=worker`).

Set `MUSTER_RUN_MIGRATIONS=false` when Alembic runs as a separate job, and use
a mounted secret file wherever possible: every secret field also reads
`MUSTER_<FIELD>_FILE` (for example `MUSTER_OKTA_TOKEN_FILE`,
`MUSTER_DATABASE_URL_FILE`). `deploy/compose.production.yaml` wires the
migration job, API, and worker together; see [DEPLOYMENT.md](../DEPLOYMENT.md).

## Releases

Muster is pre-1.0 (`0.1.0`). A release:

1. A release pull request sets the new version in `pyproject.toml`,
   `src/muster/__init__.py`, `deploy/compose.production.yaml`, and
   `frontend/package.json` (`tests/test_version.py` checks they agree).
2. After it merges with green CI, a maintainer pushes the tag:
   `git tag v0.2.0 && git push origin v0.2.0`.
3. The `release` job refuses a tag that differs from `pyproject.toml`, then
   publishes the multi-arch image to `ghcr.io/zaxounette/muster` (with SBOM and
   SLSA provenance attestations) and signs it with **keyless Sigstore**
   (GitHub Actions OIDC).

Verify a release image:

```bash
cosign verify \
  --certificate-identity-regexp "^https://github\.com/Zaxounette/muster/\.github/workflows/ci\.yml@refs/tags/v" \
  --certificate-oidc-issuer "https://token.actions.githubusercontent.com" \
  ghcr.io/zaxounette/muster:<version>
```

## Deployment notes

The image is a plain OCI container and runs unchanged on:

- **GCP** — Cloud Run (`PORT` is honoured) or GKE.
- **AWS** — ECS/Fargate or App Runner; use RDS for PostgreSQL.
- **Azure** — Container Apps or AKS; use Azure Database for PostgreSQL.
- **Local** — `docker run` or `docker compose`.

Set `MUSTER_DATABASE_URL` to the managed PostgreSQL instance, set
`MUSTER_API_TOKENS` (or `MUSTER_AUTH_MODE=team`) from the platform secret
store, and mount `MUSTER_GOOGLE_SERVICE_ACCOUNT_FILE` as a secret. Mount your
own baseline spec rather than using the bundled example.

For Cloud Run, run the API with `MUSTER_MODE=api` and the worker as a separate
single-replica service so request-driven instances do not keep background loops
alive. Set `MUSTER_RUN_MIGRATIONS=false` on API and worker and run
`alembic upgrade head` as its own job. `/readyz` returns 503 until the database
is reachable and its Alembic revision matches the code.

## Cadence tiers

| Tier | Default | Reads | Deletes stale grants? |
| --- | --- | --- | --- |
| `fast` | 300s | Workspace group state, Slack seat state | only Workspace/Slack |
| `medium` | 900s | GCP IAM bindings and federation | only GCP |
| `full` | 3600s | everything | everything; also the SLA backstop |

Each tier keeps its own watermark (`reconcile:fast`, `reconcile:medium`,
`reconcile:full`). Set a tier to `0` to disable just that loop.

## Logging and redaction

Every log line (every logger, including the uvicorn access log) is redacted
before it is written: bearer, Okta, and Slack tokens, JWTs, OAuth tokens and
client secrets in JSON or query strings, and private keys become `[redacted]`.
Stored vendor responses (history, change events, directory accounts) use the
same patterns (`redaction.py`).

## Container image SBOM and scan

- CI (`image` job) generates an SPDX JSON SBOM (`sbom.spdx.json`, uploaded as
  the `image-sbom` artifact) and scans `muster:ci` with Trivy, failing on
  fixable `HIGH` or `CRITICAL` vulnerabilities. Release builds (`release` job)
  also attach a BuildKit Syft SBOM attestation to the pushed image.
- To accept a finding temporarily, add an entry to `.trivyignore.yaml` under
  `vulnerabilities:` with `id`, `statement` (reason), and `expired_at`
  (`YYYY-MM-DD`).
