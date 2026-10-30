#!/usr/bin/env bash
# Read-only deployment health check. Never prints your secret API key.
set -euo pipefail

: "${WEBHOOK_API_BASE_URL:?Set WEBHOOK_API_BASE_URL to the deployed HTTPS base URL}"
base="${WEBHOOK_API_BASE_URL%/}"

case "$base" in
  https://*) ;;
  http://*)
    if [[ "${WEBHOOK_ALLOW_INSECURE_SMOKE:-0}" != "1" ]]; then
      echo "Error: HTTP is only allowed with WEBHOOK_ALLOW_INSECURE_SMOKE=1." >&2
      exit 2
    fi
    if [[ -n "${WEBHOOK_API_KEY:-}" ]]; then
      echo "Error: refuse to transmit a project API key over HTTP." >&2
      exit 2
    fi
    echo "WARNING: temporary HTTP smoke test only; never send keys or real webhooks."
    ;;
  *) echo "Error: WEBHOOK_API_BASE_URL must start with http:// or https://." >&2; exit 2 ;;
esac

check() {
  local path="$1" label="$2"
  local code
  code="$(curl --silent --show-error --location --max-time 15 --output /dev/null --write-out '%{http_code}' "$base$path")"
  if [[ "$code" != "200" ]]; then
    echo "FAIL: $label ($path) returned HTTP $code" >&2
    return 1
  fi
  echo "PASS: $label ($path) returned HTTP 200"
}

check "/health/" "API liveness"
check "/ready/" "PostgreSQL + Redis readiness"
check "/schema/" "OpenAPI"
check "/status/" "Delivery scheduler/worker heartbeat"

if [[ -n "${WEBHOOK_API_KEY:-}" ]]; then
  code="$(curl --silent --show-error --max-time 15 --output /dev/null --write-out '%{http_code}' \
    -H "Authorization: Bearer ${WEBHOOK_API_KEY}" "$base/api/v1/project/")"
  if [[ "$code" != "200" ]]; then
    echo "FAIL: authenticated project access returned HTTP $code" >&2
    exit 1
  fi
  echo "PASS: authenticated project access returned HTTP 200"
else
  echo "SKIP: authenticated project access (WEBHOOK_API_KEY not set)"
fi

echo "HTTP smoke checks passed. Still verify a real webhook delivery and retry."
