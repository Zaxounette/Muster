#!/usr/bin/env bash
# Smoke test of the image, used by CI.
#
#   scripts/ci-smoke.sh NAME [extra docker run options...]
#
# Starts muster:ci with the default config (zero connectors, SQLite)
# and checks it from inside the container: no published port, so the runner
# never connects to a local address. Fails at once, with the container's
# logs, when the container exits.
set -euo pipefail

name="$1"
shift
image="${SMOKE_IMAGE:-muster:ci}"

probe() {
  # $1 = path. Python is in the image; curl is not.
  docker exec "$name" python -c "import sys, urllib.request
r = urllib.request.urlopen('http://127.0.0.1:8080$1', timeout=3)
body = r.read().decode()
print(body[:5000])
sys.exit(0 if r.status == 200 else 1)"
}

fail() {
  echo "::error::$1"
  echo "--- container logs ($name) ---"
  docker logs "$name" 2>&1 | tail -60 || true
  exit 1
}

# With the default config (legacy mode, no API token) the image must
# refuse to start rather than serve an open API.
docker rm -f "$name-open" >/dev/null 2>&1 || true
if docker run --name "$name-open" "$@" "$image" >/dev/null 2>&1; then
  docker rm -f "$name-open" >/dev/null 2>&1 || true
  echo "::error::the default image started with an open API"
  exit 1
fi
# Read the logs first: with pipefail, "docker logs | grep -q" fails when grep
# exits on its first match before docker logs finishes writing.
open_logs="$(docker logs "$name-open" 2>&1 || true)"
if ! grep -q "Muster did not start" <<<"$open_logs"; then
  tail -20 <<<"$open_logs"
  echo "::error::the default image stopped, but not with the expected open-API refusal message"
  exit 1
fi
docker rm -f "$name-open" >/dev/null 2>&1 || true

docker rm -f "$name" >/dev/null 2>&1 || true
docker run -d --name "$name" \
  -e MUSTER_ENV=dev -e MUSTER_SESSION_COOKIE_SECURE=false -e MUSTER_ALLOW_OPEN_API=true \
  "$@" "$image" >/dev/null

ready=""
for _ in $(seq 1 60); do
  if [ "$(docker inspect -f '{{.State.Running}}' "$name")" != "true" ]; then
    fail "the container exited (code $(docker inspect -f '{{.State.ExitCode}}' "$name"))"
  fi
  if probe /readyz >/dev/null 2>&1; then
    ready="yes"
    break
  fi
  sleep 2
done
[ -n "$ready" ] || fail "/readyz did not answer 200 within 120 s"

probe /readyz
# Read the whole body first: with pipefail, "probe | grep -q" can fail when
# grep exits on its first match before the probe finishes writing.
ui="$(probe /ui/)" || fail "/ui/ did not answer 200"
grep -q '<div id="root">' <<<"$ui" || fail "/ui/ did not serve the dashboard"
[ "$(docker exec "$name" id -u)" = "10001" ] || fail "the container does not run as uid 10001"
# Zero connectors is the default: the overview says so.
overview="$(probe /api/v1/overview)" || fail "/api/v1/overview did not answer 200"
grep -q '"connectors":0' <<<"$overview" || fail "the default config is not zero connectors"

echo "smoke test passed: $name"
docker rm -f "$name" >/dev/null
