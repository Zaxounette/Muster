# syntax=docker/dockerfile:1@sha256:572cebbc2b15e6f84c077742952674889cb63cd5e9b80abdffcbe587b6f19183

# Dashboard build. Kept separate so the runtime image carries no Node toolchain.
# It runs on the build machine's platform: the built files are the same for
# every target, so a multi-arch build does not run Node under emulation.
# Debian slim (glibc), not Alpine: the native build tools ship gnu builds first.
# Base images by digest (multi-arch index); Dependabot proposes updates.
FROM --platform=$BUILDPLATFORM node:24-slim@sha256:f3690d9da7fcdea20facb2f14f08cbd0f6e442164d8b4bae44f11e850597b48f AS frontend

WORKDIR /ui
COPY frontend/package.json frontend/package-lock.json ./
# --ignore-scripts: no package install script runs (only fsevents has one, macOS only).
RUN npm ci --ignore-scripts --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim@sha256:5e2bdb1b0d542d5039cffb8181c65930093949194a65c365dfb1b0fe13a4fa5b AS runtime

ARG VERSION=dev
ARG REVISION=unknown

LABEL org.opencontainers.image.title="Muster" \
      org.opencontainers.image.description="Monitor that proves baseline access arrives, and that leavers' access is gone" \
      org.opencontainers.image.source="https://github.com/Zaxounette/muster" \
      org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.revision="${REVISION}"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    MUSTER_DATABASE_URL=sqlite+pysqlite:////data/baseline.db \
    MUSTER_ALEMBIC_CONFIG=/app/alembic.ini \
    MUSTER_FRONTEND_DIR=/app/frontend/dist \
    MUSTER_SECRET_FILE_DIR=/run/secrets

WORKDIR /app

# Pull Debian security patches and libatomic1 (required by regopy's native library).
RUN apt-get update \
    && apt-get upgrade -y --no-install-recommends \
    && apt-get install -y --no-install-recommends libatomic1 \
    && rm -rf /var/lib/apt/lists/*

# Dependencies first, from the lockfiles only: exact versions, and pip checks
# the SHA-256 of every file (requirements/README.md). Code changes do not bust
# this layer. build.txt also replaces the base image's pip.
COPY requirements/build.txt requirements/runtime.txt ./requirements/
RUN pip install --no-cache-dir --require-hashes -r requirements/build.txt \
    && pip install --no-cache-dir --require-hashes --no-deps -r requirements/runtime.txt

# The project itself: no dependencies to resolve, and the locked setuptools
# builds it (no download of build tools).
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir --no-deps --no-build-isolation . \
    && pip check \
    && python -c "import muster, cryptography, psycopg, regopy; print('muster', muster.__version__)"

COPY alembic.ini ./
COPY migrations ./migrations
# An example spec for demos and Compose. Production mounts its own spec
# so the example is never imported as version 1.
COPY specs ./specs
COPY --from=frontend /ui/dist ./frontend/dist

RUN useradd --create-home --uid 10001 baseline \
    && mkdir -p /data /run/secrets \
    && chown -R baseline:baseline /data

USER 10001

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=3s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=2).status == 200 else 1)"

# MUSTER_MODE=worker runs the scheduler without HTTP; every other mode serves the
# API. Honor MUSTER_PORT first, then Cloud Run's PORT, falling back to 8080.
# --proxy-headers lets uvicorn respect X-Forwarded-* from FORWARDED_ALLOW_IPS.
CMD ["sh", "-c", "if [ \"$MUSTER_MODE\" = \"worker\" ]; then exec python -m muster.worker; else exec uvicorn muster.main:app --host 0.0.0.0 --port ${MUSTER_PORT:-${PORT:-8080}} --proxy-headers; fi"]
