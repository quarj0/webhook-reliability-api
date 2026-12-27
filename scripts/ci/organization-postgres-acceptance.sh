# Sourced exclusively by scripts/ci/rootless-docker.sh after daemon verification.
[[ "${mode:-}" == organization-ci ]] || exit 1
if [[ "${RUNNER_ENVIRONMENT:-}" == github-hosted ]]; then
  [[ "${DOCKER_HOST:-}" == unix:///var/run/docker.sock ]] || exit 1
else
  [[ "${DOCKER_HOST:-}" == "unix://$XDG_RUNTIME_DIR/docker.sock" ]] || exit 1
fi

start_fixture() {
  local image="$1" user="$2" password="$3" database="$4" binding="$5"
  go_load_db="$(docker -H "$DOCKER_HOST" run -d \
    -p "$binding" -e "POSTGRES_USER=$user" -e "POSTGRES_PASSWORD=$password" \
    -e "POSTGRES_DB=$database" --health-cmd "pg_isready -h 127.0.0.1 -U $user -d $database" \
    --health-interval 1s "$image")"
  local ready=0
  for _ in {1..60}; do
    if [[ "$(docker -H "$DOCKER_HOST" inspect --format '{{.State.Health.Status}}' "$go_load_db")" == healthy ]]; then
      ready=1
      break
    fi
    sleep 1
  done
  [[ "$ready" == 1 ]] || { echo "Disposable fixture did not become healthy." >&2; exit 1; }
}
stop_fixture() {
  docker -H "$DOCKER_HOST" rm -f -v "$go_load_db" >/dev/null
  go_load_db=""
}

# Allocate an ephemeral loopback port in the verified private daemon.
# Never fall back to a host or production database.
start_fixture postgres:18 ci synthetic-erasure-ci-only hookstride_ci 127.0.0.1::5432
binding="$(docker -H "$DOCKER_HOST" port "$go_load_db" 5432/tcp)"
[[ "$binding" =~ ^127\.0\.0\.1:[0-9]+$ ]]
export DJANGO_DEBUG=1 HOOKSTRIDE_API_DEV=0 CACHE_URL=""
unset POSTGRES_HOST POSTGRES_CONNECT_HOSTADDR POSTGRES_CONNECT_PORT
export DATABASE_URL="postgresql://ci:synthetic-erasure-ci-only@$binding/hookstride_ci"
export HOOKSTRIDE_ERASURE_TEST_DATABASE_URL="postgresql://ci:synthetic-erasure-ci-only@$binding/hookstride_erasure_test"
uv run python -c 'import os, psycopg; c=psycopg.connect(os.environ["DATABASE_URL"], autocommit=True); c.execute("CREATE DATABASE hookstride_erasure_test"); c.close()'
uv run pytest -q -rs tests/test_account_erasure.py tests/test_automatic_payment_reconciliation.py tests/test_provider_payment_status.py tests/test_paystack_refunds.py tests/test_hookstride_billing.py
uv run python -c 'import os, psycopg; c=psycopg.connect(os.environ["DATABASE_URL"], autocommit=True); c.execute("CREATE DATABASE hookstride_erasure_restore_go"); c.execute("CREATE DATABASE hookstride_erasure_restore_journal"); c.close()'
ERASURE_SNAPSHOT_PG_CONTAINER="$go_load_db" uv run pytest -q -rs tests/test_account_erasure_snapshot.py
stop_fixture
unset HOOKSTRIDE_ERASURE_TEST_DATABASE_URL

# Resource capacity tests use their own disposable database and original credentials.
start_fixture postgres:18 ci synthetic-resource-only hookstride_ci 127.0.0.1::5432
binding="$(docker -H "$DOCKER_HOST" port "$go_load_db" 5432/tcp)"
[[ "$binding" =~ ^127\.0\.0\.1:[0-9]+$ ]]
export DATABASE_URL="postgresql://ci:synthetic-resource-only@$binding/hookstride_ci"
uv run python manage.py makemigrations --check --dry-run
uv run pytest -q -rs tests/test_api_key_capacity.py tests/test_destination_management_api.py tests/test_tasks.py tests/test_hookstride_billing.py tests/test_workspace_creation.py tests/test_bulk_replay.py tests/test_go_project_sync.py tests/test_postgres_reliability.py tests/test_workspace_admission_guard.py tests/test_django_admission_freeze.py tests/test_django_event_admission_fence.py tests/test_workspace_entitlements.py tests/test_paystack_refunds.py
# Explicitly require the new scoped forwarding lock-wait cases on real PostgreSQL.
uv run pytest -q -rs --junitxml="$base/forwarding-locks.xml" \
  tests/test_local_forwarding_live.py::PostgreSQLLocalConcurrencyTests::test_create_rechecks_revoked_bearer_after_project_lock \
  tests/test_local_forwarding_live.py::PostgreSQLLocalConcurrencyTests::test_poll_rechecks_expired_bearer_after_session_lock \
  tests/test_local_forwarding_live.py::PostgreSQLLocalConcurrencyTests::test_ack_rechecks_membership_after_session_lock
python3 - "$base/forwarding-locks.xml" <<'PY'
import sys
from xml.etree import ElementTree
cases = ElementTree.parse(sys.argv[1]).findall(".//testcase")
assert len(cases) == 3 and all(not list(case) for case in cases), (
    "Mandatory forwarding PostgreSQL lock-wait cases did not pass"
)
PY
stop_fixture
unset DATABASE_URL DJANGO_DEBUG

# Keep Go's PostgreSQL version, race detector and all ten acceptance cases.
start_fixture postgres:17-alpine postgres disposable-fixture-only hookstride_data_plane_test 127.0.0.1::5432
binding="$(docker -H "$DOCKER_HOST" port "$go_load_db" 5432/tcp)"
[[ "$binding" =~ ^127\.0\.0\.1:[0-9]+$ ]]
export HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL="postgresql://postgres:disposable-fixture-only@$binding/hookstride_data_plane_test?sslmode=disable"
(
  cd dataplane
  go test -race -count=1 -timeout=150s -json -run '^TestAutoReplayAfterReceiverRecovery$' . | tee "$base/go-auto-replay.jsonl"
)
python3 - "$base/go-auto-replay.jsonl" <<'PY'
import json
import sys
from pathlib import Path

parent = "TestAutoReplayAfterReceiverRecovery"
rows = [json.loads(line) for line in Path(sys.argv[1]).read_text().splitlines()]
cases = {
    row["Test"]: row["Action"]
    for row in rows
    if row.get("Test", "").startswith(parent)
    and row["Action"] in {"pass", "fail", "skip"}
}
assert cases.get(parent) == "pass", "Automatic replay fixture did not run"
assert len(cases) >= 11 and set(cases.values()) == {"pass"}, cases
assert cases.get(parent + "/pre-activation_backlog_stays_failed") == "pass"
PY
stop_fixture
unset HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL
