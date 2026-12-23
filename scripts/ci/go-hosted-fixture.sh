#!/usr/bin/env bash
# Hosted-only, synthetic PostgreSQL Go benchmarks. No production credentials.
set -Eeuo pipefail
mode="${1:?fixture mode required}"
[[ "${RUNNER_ENVIRONMENT:-}" == github-hosted &&
   "${GITHUB_ACTIONS:-}" == true &&
   "${GITHUB_REPOSITORY:-}" == quarj0/webhook-reliability-api &&
   "${GITHUB_SHA:-}" == "$(git rev-parse --verify HEAD)" ]] || exit 1
case "$mode" in
  go-load|go-diagnostics)
    [[ "$GITHUB_REF" == refs/heads/backend-dev && "$GITHUB_EVENT_NAME" == workflow_dispatch ]] ;;
  go-delivery-load)
    [[ ( "$GITHUB_REF" == refs/heads/backend-dev && "$GITHUB_EVENT_NAME" == workflow_dispatch ) ||
       ( "$GITHUB_REF" == refs/heads/perf/delivery-latency && "$GITHUB_EVENT_NAME" == push ) ]] ;;
  go-ci-reliability|go-ci-open-loop)
    [[ "$GITHUB_REF" == refs/heads/backend-dev ||
       "$GITHUB_REF" == refs/heads/release/backend-dev-reconciliation ||
       "$GITHUB_REF" == refs/heads/integration/auto-replay-* ]]
    [[ "$GITHUB_EVENT_NAME" == push || "$GITHUB_EVENT_NAME" == workflow_dispatch ]] ;;
  *) exit 2 ;;
esac
umask 077
base="$(mktemp -d "$RUNNER_TEMP/hookstride-go.XXXXXXXX")"
export DOCKER_HOST=unix:///var/run/docker.sock
export DOCKER_CONFIG="$base/config"
mkdir -m 700 "$DOCKER_CONFIG"
unset DOCKER_CONTEXT
go_load_db=""
cleanup() {
  local status=$?
  trap - EXIT
  if [[ -n "$go_load_db" ]]; then
    docker -H "$DOCKER_HOST" rm -f -v "$go_load_db" >/dev/null || status=1
  fi
  rm -rf -- "$base"
  exit "$status"
}
trap cleanup EXIT
docker -H "$DOCKER_HOST" info >/dev/null
case "$mode" in
  go-load|go-diagnostics|go-delivery-load|go-reliability-test|go-ci-reliability|go-ci-open-loop)
    # Closed-loop benchmarks with fixture credentials and a
    # throwaway database. Nothing is routed to staging or external receivers.
    # Put the test binary in the PostgreSQL network namespace so the
    # fixture does not measure RootlessKit's port forwarding overhead.
    (
      cd dataplane
      CGO_ENABLED=0 go test -c -o "$base/go-intake.test" .
      if [[ "$mode" == go-reliability-test || "$mode" == go-ci-reliability ]]; then
        CGO_ENABLED=0 go build -o "$base/hookstride-soak" ./cmd/soak
        CGO_ENABLED=0 go build -o "$base/hookstride-data-plane" .
      fi
    )
    if [[ "$mode" == go-diagnostics ]]; then
      python3 scripts/ci/go-intake-diagnostics.py "$base/go-intake.test"
      exit
    fi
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
    if [[ "$mode" == go-ci-open-loop ]]; then
      # The nested container reports all six host CPUs. Keep Go within the
      # three-CPU runner budget with headroom for the fixture PostgreSQL.
      docker -H "$DOCKER_HOST" exec -e HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL \
        -e GOMAXPROCS=2 -e HOOKSTRIDE_OPEN_LOOP=1 "$go_load_db" /tmp/go-intake.test \
        -test.count=1 -test.timeout=90s -test.run '^TestOpenLoop(ProjectIsolation|SevenProjectCapacity)$' -test.v \
        | tee "$base/open-loop.log"
      grep -F -- '--- PASS: TestOpenLoopProjectIsolation' "$base/open-loop.log"
      grep -F -- '--- PASS: TestOpenLoopSevenProjectCapacity' "$base/open-loop.log"
      exit 0
    fi
    load_status=0
    tests=(TestIntakeLatencyUnderTenantLoad TestManagedInboundStagingBenchmark)
    if [[ "$mode" == go-delivery-load ]]; then
      tests=(TestDeliveryWakeupAfterCommit TestDeliveryLatencyUnderConcurrentIntake TestV2MixedAcceptanceDelivery)
    fi
    if [[ "$mode" == go-reliability-test || "$mode" == go-ci-reliability ]]; then
      docker -H "$DOCKER_HOST" cp "$base/hookstride-soak" "$go_load_db:/tmp/hookstride-soak"
      docker -H "$DOCKER_HOST" exec -e HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL \
        -e HOOKSTRIDE_SOAK_BINARY=/tmp/hookstride-soak "$go_load_db" /tmp/go-intake.test \
        -test.count=1 -test.run '^TestSyntheticSoakCommandSmoke$' -test.timeout=60s -test.v
      docker -H "$DOCKER_HOST" exec -e HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL \
        "$go_load_db" /tmp/go-intake.test -test.count=1 -test.run 'Test(EventListScopesFiltersAndPaginatesDeliveryHistory|SingleSubmissionReturnsRetainedEventAndKeepsCompactReceipt|LegacyAcceptanceReceiptPreventsNewDelivery|WorkspaceIntakeGrant|DeadLetters|BulkReplay|DestinationCircuit|InboundConditions|InboundConcurrentDelivery|InboundTransform|MultiTenantReconciliationAfterProcessKill|DeliveryClaimAuthorityFencesLegacyWorkerBeforeV2|DeliveryLeaseRecoveryAfterUnrecordedSuccess|DeliveryWorkerPollsExpiredLeaseWithoutWakeup|DeliveryProxyOutageLeavesRetryBudgetIntact|DeliveryWakeupAfterCommit|ProjectAdmission|SharedProjectRate|ProjectTokenBucket|FairWriter|DestinationPermit|DeliveryTransportColdWarm|DeliveryHTTPTrace|DestinationAdaptivePermit|DeliveryExtendedOutage|DestinationRecoveryHealth|RecoveryNotice)' -test.timeout=3m -test.v
      # Do not let database-backed Auto-Replay tests silently skip in the
      # race-only invocation. Require a positive PostgreSQL test receipt.
      docker -H "$DOCKER_HOST" exec -e HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL \
        "$go_load_db" /tmp/go-intake.test -test.count=1 -test.run '^Test(AutoReplayAfterReceiverRecovery|ScheduledReservationRestrictedWorker|CommissionedReplayRequiresExplicitRestrictedStagingRuntime)$' \
        -test.timeout=3m -test.v | tee "$base/auto-replay.log"
      grep -F -- '--- PASS: TestAutoReplayAfterReceiverRecovery' "$base/auto-replay.log"
      grep -F -- '--- PASS: TestScheduledReservationRestrictedWorker' "$base/auto-replay.log"
      grep -F -- '--- PASS: TestCommissionedReplayRequiresExplicitRestrictedStagingRuntime' "$base/auto-replay.log"
      # Test the exact operator renderer, not merely the experimental DDL.
      docker -H "$DOCKER_HOST" exec "$go_load_db" createdb -U postgres hookstride_go_staging
      docker -H "$DOCKER_HOST" cp "$base/hookstride-data-plane" "$go_load_db:/tmp/hookstride-data-plane"
      docker -H "$DOCKER_HOST" exec -e HOOKSTRIDE_DATA_PLANE_DATABASE_URL="${HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL/hookstride_data_plane_test/hookstride_go_staging}" \
        "$go_load_db" /tmp/hookstride-data-plane init-schema
      staging_target="$(docker -H "$DOCKER_HOST" exec "$go_load_db" psql -X -Atq -U postgres -d hookstride_go_staging \
        -c 'SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton')"
      bash deploy/go-staging/render-fleet-bootstrap.sh "$staging_target" \
        | docker -H "$DOCKER_HOST" exec -i "$go_load_db" psql -X -v ON_ERROR_STOP=1 -U postgres -d hookstride_go_staging
      bash deploy/go-staging/render-auto-replay-install.sh "$staging_target" \
        | docker -H "$DOCKER_HOST" exec -i "$go_load_db" psql -X -v ON_ERROR_STOP=1 -U postgres -d hookstride_go_staging
      docker -H "$DOCKER_HOST" exec -i "$go_load_db" psql -X -v ON_ERROR_STOP=1 -U postgres -d hookstride_go_staging \
        < scripts/ci/auto-replay-staging-receipt.sql | tee "$base/staging-replay.log"
      grep -F -- 'PASS: actual staging replay install, restricted worker receipt, scoped dispatch, sealed grant' "$base/staging-replay.log"
      docker -H "$DOCKER_HOST" exec -i "$go_load_db" psql -X -v ON_ERROR_STOP=1 -v worker_flow=1 -U postgres -d hookstride_go_staging \
        < scripts/ci/auto-replay-staging-receipt.sql
      docker -H "$DOCKER_HOST" exec -e HOOKSTRIDE_STAGING_REPLAY_FIXTURE=1 \
        -e HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL="${HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL/hookstride_data_plane_test/hookstride_go_staging}" \
        "$go_load_db" /tmp/go-intake.test -test.count=1 -test.run '^TestCommissionedReplayActualClaimDispatch$' \
        -test.timeout=30s -test.v | tee "$base/staging-worker.log"
      grep -F -- '--- PASS: TestCommissionedReplayActualClaimDispatch' "$base/staging-worker.log"

      # Open-loop capacity runs on a separate disposable fixture in Go reliability CI.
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
      exit
    fi
    for test_name in "${tests[@]}"; do
      docker -H "$DOCKER_HOST" exec \
        -e HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL -e HOOKSTRIDE_INTAKE_LOAD=1 -e HOOKSTRIDE_DELIVERY_LOAD=1 -e HOOKSTRIDE_MIXED_LOAD=1 \
        "$go_load_db" /tmp/go-intake.test -test.count=1 -test.run "^$test_name$" \
        -test.timeout=8m -test.v || load_status=1
    done
    exit "$load_status"
    ;;
esac
