#!/usr/bin/env bash
# Acceptance only: requires a separate, disposable local PostgreSQL fixture.
set -Eeuo pipefail
umask 077
cd "$(dirname "${BASH_SOURCE[0]}")/../.."
tmp="$(mktemp -d "${RUNNER_TEMP:-${TMPDIR:-/tmp}}/paired-analytics.XXXXXXXX")"
trap 'rm -rf -- "$tmp"' EXIT

export HOOKSTRIDE_DJANGO_ANALYTICS_CONTRACT_FILE="$tmp/django.json"
export HOOKSTRIDE_GO_ANALYTICS_CONTRACT_FILE="$tmp/go.json"

if [[ "${1:-}" == --rootless-ci ]]; then
  [[ $# -eq 1 ]] || exit 2
  bash scripts/ci/rootless-docker.sh go-analytics-contract
else
  [[ $# -eq 0 ]] || exit 2
  python3 - <<'PY'
import os
from urllib.parse import urlsplit

try:
    dsn = urlsplit(os.environ["HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL"])
    safe = (
        dsn.scheme == "postgresql"
        and dsn.hostname == "127.0.0.1"
        and dsn.port is not None
        and dsn.path == "/hookstride_data_plane_test"
        and dsn.query == "sslmode=disable"
        and not dsn.fragment
    )
except (ValueError, KeyError):
    safe = False
if not safe:
    raise SystemExit("Use a new disposable loopback PostgreSQL fixture, not a deployed service.")
PY

(
  cd dataplane
  go test -count=1 -timeout=90s -run '^TestDeliveryMetricsScopesProjectAndSeparatesQueueFromCohort$' .
  )
fi
test -s "$HOOKSTRIDE_GO_ANALYTICS_CONTRACT_FILE"

env -i PATH="$PATH" HOME="$HOME" DJANGO_DEBUG=1 \
    DJANGO_SETTINGS_MODULE=config.billing_test_settings \
    DJANGO_SECRET_KEY=disposable-paired-analytics-test-secret-only \
    HOOKSTRIDE_DJANGO_ANALYTICS_CONTRACT_FILE="$HOOKSTRIDE_DJANGO_ANALYTICS_CONTRACT_FILE" \
    uv run --frozen pytest -q tests/test_control_delivery_window_metrics.py \
      -k test_generated_chart_contract_from_django_http
test -s "$HOOKSTRIDE_DJANGO_ANALYTICS_CONTRACT_FILE"

(
  cd frontend
  node --test tests/runtime/delivery-trend.test.mjs
)
