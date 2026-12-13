#!/usr/bin/env bash
# Disposable PostgreSQL reliability fixture, on an ephemeral GitHub-hosted VM.
set -Eeuo pipefail

if [[ "${GITHUB_ACTIONS:-}" != true || "${RUNNER_ENVIRONMENT:-}" != github-hosted ||
      "${GITHUB_REPOSITORY:-}" != quarj0/webhook-reliability-api ||
      ( "${GITHUB_EVENT_NAME:-}" != push && "${GITHUB_EVENT_NAME:-}" != workflow_dispatch ) ]]; then
  echo 'Refusing to run the hosted Docker fixture outside trusted hosted CI.' >&2
  exit 1
fi
# This socket belongs solely to the disposable hosted VM, never Contabo.
export DOCKER_HOST=unix:///var/run/docker.sock
base="$(mktemp -d "${RUNNER_TEMP}/hookstride-go-fixture.XXXXXXXX")"
go_load_db=""
cleanup() {
  if [[ -n "$go_load_db" ]]; then
    docker -H "$DOCKER_HOST" rm -f "$go_load_db" >/dev/null 2>&1 || true
  fi
  rm -rf -- "$base"
}
trap cleanup EXIT

(
  cd dataplane
  CGO_ENABLED=0 go test -c -o "$base/go-intake.test" .
  CGO_ENABLED=0 go build -o "$base/hookstride-soak" ./cmd/soak
)

POSTGRES_PASSWORD="$(openssl rand -hex 24)"
HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL="postgresql://postgres:$POSTGRES_PASSWORD@127.0.0.1:5432/hookstride_data_plane_test?sslmode=disable"
export POSTGRES_PASSWORD HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL
go_load_db="$(docker -H "$DOCKER_HOST" run -d \
  --network none -e POSTGRES_DB=hookstride_data_plane_test -e POSTGRES_PASSWORD \
  --health-cmd 'pg_isready -h 127.0.0.1 -U postgres' \
  --health-interval 1s postgres:17-alpine)"
ready=0
for _ in {1..45}; do
  if [[ "$(docker -H "$DOCKER_HOST" inspect --format '{{.State.Health.Status}}' "$go_load_db")" == healthy ]]; then
    ready=1
    break
  fi
  sleep 1
done
if (( ready != 1 )); then
  echo "The disposable PostgreSQL fixture did not become healthy." >&2
  exit 1
fi
unset POSTGRES_PASSWORD
docker -H "$DOCKER_HOST" cp "$base/go-intake.test" "$go_load_db:/tmp/go-intake.test"
docker -H "$DOCKER_HOST" cp "$base/hookstride-soak" "$go_load_db:/tmp/hookstride-soak"
docker -H "$DOCKER_HOST" exec -e HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL \
  -e HOOKSTRIDE_SOAK_BINARY=/tmp/hookstride-soak "$go_load_db" /tmp/go-intake.test \
  -test.count=1 -test.run '^TestSyntheticSoakCommandSmoke$' -test.timeout=60s -test.v
docker -H "$DOCKER_HOST" exec -e HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL \
  "$go_load_db" /tmp/go-intake.test -test.count=1 -test.run 'Test(WorkspaceIntakeGrant|DeadLetters|BulkReplay|DestinationCircuit|InboundConditions|InboundConcurrentDelivery|InboundTransform|MultiTenantReconciliationAfterProcessKill|DeliveryLeaseRecoveryAfterUnrecordedSuccess|DeliveryWorkerPollsExpiredLeaseWithoutWakeup|DeliveryProxyOutageLeavesRetryBudgetIntact|DeliveryWakeupAfterCommit|ProjectAdmission|SharedProjectRate|ProjectTokenBucket|FairWriter|DestinationPermit|DeliveryTransportColdWarm|DeliveryHTTPTrace|DestinationAdaptivePermit|DeliveryExtendedOutage|DestinationRecoveryHealth|RecoveryNotice)' -test.timeout=3m -test.v
# Open-loop capacity runs on a separate ephemeral worker in Go reliability CI.
if [[ "$GITHUB_REF" == refs/heads/feature/go-extended-outage-recovery ]]; then
  docker -H "$DOCKER_HOST" exec -e HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL \
    -e HOOKSTRIDE_OUTAGE_STRESS=1 "$go_load_db" /tmp/go-intake.test \
    -test.count=1 -test.run '^TestDeliveryExtendedOutageStress$' -test.timeout=120s -test.v
fi
# Hard-stop only the disposable, network-isolated fixture container.
docker -H "$DOCKER_HOST" exec -d -e HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL \
  -e HOOKSTRIDE_POSTGRES_CRASH_PHASE=prepare "$go_load_db" \
  /tmp/go-intake.test -test.run '^TestPostgresCrashRecovery$' -test.count=1 -test.timeout=30s
crash_ready=0
for _ in {1..100}; do
  if docker -H "$DOCKER_HOST" exec "$go_load_db" test -f /tmp/hookstride-crash-ready; then
    crash_ready=1
    break
  fi
  sleep 0.1
done
[[ "$crash_ready" == 1 ]] || { echo "Crash fixture did not prepare an open transaction."; exit 1; }
docker -H "$DOCKER_HOST" kill --signal KILL "$go_load_db" >/dev/null
docker -H "$DOCKER_HOST" start "$go_load_db" >/dev/null
ready=0
for _ in {1..45}; do
  if docker -H "$DOCKER_HOST" exec "$go_load_db" pg_isready -h 127.0.0.1 -U postgres >/dev/null 2>&1; then
    ready=1
    break
  fi
  sleep 1
done
[[ "$ready" == 1 ]] || { echo "PostgreSQL did not recover."; exit 1; }
docker -H "$DOCKER_HOST" exec -e HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL \
  -e HOOKSTRIDE_POSTGRES_CRASH_PHASE=verify "$go_load_db" \
  /tmp/go-intake.test -test.run '^TestPostgresCrashRecovery$' -test.count=1 -test.timeout=30s -test.v
