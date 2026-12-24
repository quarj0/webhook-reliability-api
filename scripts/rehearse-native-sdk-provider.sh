#!/usr/bin/env bash
# Test-only, locally generated signature fixtures. Requires Go, Python 3.14,
# Node >=20, npm, and a freshly created disposable PostgreSQL database.
set -euo pipefail
repo=$(cd -- "$(dirname -- "$0")/.." && pwd)
: "${HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL:?set a disposable loopback PostgreSQL test URL}"
python3 - <<'PY'
import os
from urllib.parse import urlsplit
url = urlsplit(os.environ["HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL"])
if not (
    url.scheme == "postgresql" and url.hostname == "127.0.0.1"
    and url.port is not None and url.path == "/hookstride_data_plane_test"
    and url.query == "sslmode=disable" and not url.fragment
):
    raise SystemExit("Expected a disposable loopback hookstride_data_plane_test database")
PY
umask 077
fixture_root=$(mktemp -d /tmp/hs-native-sdk.XXXXXXXX)
trap 'rm -rf -- "$fixture_root"' EXIT
cp "$repo"/dataplane/testdata/native-sdk-rehearsal/{generate.mjs,package.json,package-lock.json} "$fixture_root"
(
  cd "$fixture_root"
  npm ci --ignore-scripts --no-audit --no-fund --cache "$fixture_root/npm-cache" --registry https://registry.npmjs.org/
  node generate.mjs "$fixture_root/fixtures.json"
)
export HOOKSTRIDE_NATIVE_SDK_FIXTURES="$fixture_root/fixtures.json"
(
  cd "$repo/dataplane"
  go test -count=1 -run '^TestExternalSDKGeneratedCallbacks$' -v .
)
