#!/usr/bin/env bash
# Run from a developer checkout against a freshly created disposable Go DB.
# Requires Java 21+, Python 3.12+, Git, curl, and the repository's Go toolchain.
set -euo pipefail

repo=$(cd -- "$(dirname -- "$0")/.." && pwd)
: "${HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL:?set the isolated loopback PostgreSQL test DB URL}"
# Refuse remote and indirect targets before downloading or starting fixtures.
python3 - <<'PY'
import os
from urllib.parse import urlsplit

url = urlsplit(os.environ["HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL"])
if not (
    url.scheme == "postgresql"
    and url.hostname == "127.0.0.1"
    and url.port is not None
    and url.path == "/hookstride_data_plane_test"
    and url.query == "sslmode=disable"
    and not url.fragment
):
    raise SystemExit("Expected a disposable loopback hookstride_data_plane_test database")
PY

umask 077
fixture_root=$(mktemp -d /tmp/hs-gitbucket-fixture.XXXXXXXX)
pid=""
cleanup() {
  if [[ -n "$pid" ]]; then
    kill "$pid" 2>/dev/null || true
    wait "$pid" 2>/dev/null || true
  fi
  rm -rf -- "$fixture_root"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

# Official release asset SHA-256, verified from GitHub expanded assets for 4.48.0.
war_sha=bbd08775a5a19d51a4358f481fb16eceecb992b2b0c83bfac414e54717310359
war="$fixture_root/gitbucket.war"
if [[ -n "${GITBUCKET_FIXTURE_WAR:-}" ]]; then
  cp -- "$GITBUCKET_FIXTURE_WAR" "$war"
else
  curl --proto '=https' --proto-redir '=https' --fail --silent --show-error \
    --location --retry 1 --max-time 120 \
    'https://github.com/gitbucket/gitbucket/releases/download/4.48.0/gitbucket.war' -o "$war"
fi
printf '%s  %s\n' "$war_sha" "$war" | sha256sum --check --status

export FIXTURE_ROOT="$fixture_root"
GITBUCKET_FIXTURE_PORT=$(python3 - <<'PY'
import socket

with socket.socket() as sock:
    sock.bind(("127.0.0.1", 0))
    print(sock.getsockname()[1])
PY
)
export GITBUCKET_FIXTURE_PORT
mkdir "$fixture_root/provider"
# Keep GitBucket's private-address guard on. Permit only the owned loopback
# callback listener in this throwaway instance. No Hookstride policy is changed.
printf '%s\n' 'webhook.block_private_address=true' 'webhook.whitelist=127.0.0.1/32' \
  > "$fixture_root/provider/gitbucket.conf"
env -u JAVA_TOOL_OPTIONS -u _JAVA_OPTIONS -u JDK_JAVA_OPTIONS \
  GITBUCKET_HOME="$fixture_root/provider" \
  java -Duser.home="$fixture_root/provider" -jar "$war" \
  --host=127.0.0.1 "--port=$GITBUCKET_FIXTURE_PORT" \
  > "$fixture_root/provider.log" 2>&1 &
pid=$!
python3 "$repo/dataplane/testdata/gitbucket_callback_fixture.py"

export HOOKSTRIDE_SIGNED_GITBUCKET_FIXTURE="$fixture_root/capture.json"
(
  cd "$repo/dataplane"
  go test -count=1 -run '^TestRealGitBucketPushPrivateRehearsal$' -v .
)
