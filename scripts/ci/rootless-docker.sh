#!/usr/bin/env bash
# A disposable rootless Docker daemon for trusted CI. Never use /var/run/docker.sock.
set -Eeuo pipefail

mode="$1"
case "$mode" in
  main|backend-dev|go-load|go-diagnostics|go-delivery-load|go-reliability-test) ;;
  *) echo "Usage: $0 main|backend-dev|go-load|go-diagnostics|go-delivery-load|go-reliability-test" >&2; exit 2 ;;
esac

# Never execute PR code on the persistent runner. The benchmark is manual
# except for the explicitly allowed delivery benchmark branch.
expected_event=push
if [[ "$mode" == go-load || "$mode" == go-diagnostics ]]; then
  expected_event=workflow_dispatch
elif [[ "$mode" == go-delivery-load && "$GITHUB_REF" == refs/heads/backend-dev ]]; then
  expected_event=workflow_dispatch
fi
if [[ "$GITHUB_EVENT_NAME" != "$expected_event" || "$GITHUB_REPOSITORY" != "quarj0/webhook-reliability-api" ]]; then
  echo "Refusing a container build for an untrusted event." >&2
  exit 1
fi
if [[ "$mode" == main && "$GITHUB_REF" != refs/heads/main ]] ||
   [[ "$mode" == backend-dev && "$GITHUB_REF" != refs/heads/backend-dev &&
      "$GITHUB_REF" != refs/heads/ops/staging-ci-optimization &&
      "$GITHUB_REF" != refs/heads/ops/staging-ghcr ]] ||
   [[ ( "$mode" == go-load || "$mode" == go-diagnostics ) && "$GITHUB_REF" != refs/heads/backend-dev ]] ||
   [[ "$mode" == go-delivery-load && "$GITHUB_REF" != refs/heads/backend-dev && "$GITHUB_REF" != refs/heads/perf/delivery-latency ]] ||
   [[ "$mode" == go-reliability-test && "$GITHUB_REF" != refs/heads/feature/go-dead-letter-bulk-replay && "$GITHUB_REF" != refs/heads/feature/go-destination-circuit-breaker && "$GITHUB_REF" != refs/heads/feature/go-conditional-routing && "$GITHUB_REF" != refs/heads/feature/go-payload-transformations && "$GITHUB_REF" != refs/heads/feature/go-durability-gates && "$GITHUB_REF" != refs/heads/feature/go-project-admission && "$GITHUB_REF" != refs/heads/feature/go-shared-fairness && "$GITHUB_REF" != refs/heads/feature/go-reliability-hardening && "$GITHUB_REF" != refs/heads/feature/go-open-loop-validation && "$GITHUB_REF" != refs/heads/feature/go-delivery-hardening-tests && "$GITHUB_REF" != refs/heads/feature/go-delivery-timing-hardening && "$GITHUB_REF" != refs/heads/feature/go-seven-project-capacity && "$GITHUB_REF" != refs/heads/feature/go-adaptive-destination && "$GITHUB_REF" != refs/heads/feature/go-recovery-replay-hardening && "$GITHUB_REF" != refs/heads/feature/go-sustained-intake-hardening && "$GITHUB_REF" != refs/heads/feature/go-batched-authorization && "$GITHUB_REF" != refs/heads/feature/go-extended-outage-recovery && "$GITHUB_REF" != refs/heads/backend-dev ]]; then
  echo "Refusing to build from an unexpected branch." >&2
  exit 1
fi
expected_user=gha-hookstride
if [[ "$mode" != main ]]; then
  expected_user=gha-hookstride-ci
fi
if [[ "$(id -un)" != "$expected_user" ]]; then
  echo "CI mode $mode must run as $expected_user." >&2
  exit 1
fi
if id -nG | tr ' ' '\n' | grep -qx docker; then
  echo "Runner must not belong to the production Docker group." >&2
  exit 1
fi
# Host package managers may remove slirp4netns as an unused dependency.
# A downloaded binary without libslirp0 fails at runtime and RootlessKit
# falls back to a network driver that may not support our isolated socket path.
# Retrieve both signed Ubuntu packages inside the job; no sudo or host changes.
slirp_helper_dir=""
if ! command -v slirp4netns >/dev/null 2>&1 || ! slirp4netns --help >/dev/null 2>&1; then
  slirp_helper_dir="$(mktemp -d "$RUNNER_TEMP/slirp.XXXXXXXX")"
  (cd "$slirp_helper_dir" && \
    apt-get download slirp4netns libslirp0 >/dev/null && \
    dpkg-deb -x slirp4netns_*.deb "$slirp_helper_dir/unpacked" && \
    dpkg-deb -x libslirp0_*.deb "$slirp_helper_dir/unpacked")
  libslirp_file="$(find "$slirp_helper_dir/unpacked/usr/lib" -type f \
    -name 'libslirp.so.0*' -print -quit)"
  if [[ -z "$libslirp_file" ]]; then
    echo "Downloaded libslirp0 package does not contain the expected library." >&2
    exit 1
  fi
  export LD_LIBRARY_PATH="$(dirname "$libslirp_file")${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
  export PATH="$slirp_helper_dir/unpacked/usr/bin:$PATH"
fi
if ! slirp4netns --help >/dev/null 2>&1; then
  echo "slirp4netns cannot load its runtime libraries; rootless Docker cannot start." >&2
  exit 1
fi
for tool in docker dockerd-rootless.sh rootlesskit newuidmap newgidmap slirp4netns; do
  if ! command -v "$tool" >/dev/null 2>&1; then
    echo "Missing rootless Docker prerequisite: $tool" >&2
    echo "For newuidmap/newgidmap, install: sudo apt install -y uidmap" >&2
    exit 1
  fi
done

# newuidmap/newgidmap require setuid; NoNewPrivileges=true blocks rootless UID mapping.
if grep -Eq '^NoNewPrivs:[[:space:]]+1$' /proc/self/status; then
  echo "Hookstride runner has NoNewPrivileges=true; rootless UID mapping cannot start." >&2
  exit 1
fi

# The Dockerfile image build can run without a user manager; dev Squid tests
# require a running systemd user manager to start rootless containers.
if [[ "$mode" != main ]]; then
  hookstride_uid="$(id -u)"
  cgroup_path="/sys/fs/cgroup/user.slice/user-${hookstride_uid}.slice/cgroup.controllers"
  bus_path="/run/user/${hookstride_uid}/bus"
  if [[ ! -e "$cgroup_path" || ! -S "$bus_path" ]]; then
    echo "Rootless container cgroup or user bus is missing." >&2
    echo "On Contabo run: sudo loginctl enable-linger ${expected_user}" >&2
    echo "Then run: sudo systemctl start user@${hookstride_uid}.service" >&2
    exit 1
  fi
  export DBUS_SESSION_BUS_ADDRESS="unix:path=$bus_path"
fi

umask 077
base="$(mktemp -d "$RUNNER_TEMP/hsd.XXXXXXXX")"
socket_base=""
daemon_pid=""
compose_started=0
cleanup() {
  local status=$?
  trap - EXIT
  set +e
  if [[ -n "${hook_worker:-}" ]]; then
    docker -H "$DOCKER_HOST" rm -f "$hook_worker" >/dev/null 2>&1 || true
  fi
  if [[ -n "${go_load_db:-}" ]]; then
    docker -H "$DOCKER_HOST" rm -f -v "$go_load_db" >/dev/null 2>&1 || status=1
  fi
  if [[ "$mode" == backend-dev && "$compose_started" == 1 ]]; then
    docker -H "$DOCKER_HOST" compose -f docker-compose.api-dev.yml down --remove-orphans --volumes >/dev/null 2>&1 || true
  fi
  if (( status != 0 )); then
    echo "Rootless builder diagnostics:" >&2
    tail -n 70 "$base/dockerd.log" >&2 2>/dev/null || true
  fi
  # Delete images, cache and layers THROUGH the verified rootless daemon,
  # before its user namespace disappears (some layers have subordinate UIDs).
  if [[ "${data_root:-}" == "$base/data" ]]; then
    if ! docker -H "$DOCKER_HOST" system prune -af --volumes >/dev/null; then
      echo "Rootless image/cache cleanup failed." >&2
      status=1
    fi
  fi
  if [[ -n "$daemon_pid" ]]; then
    kill "$daemon_pid" 2>/dev/null || true
    for _ in {1..20}; do
      kill -0 "$daemon_pid" 2>/dev/null || break
      sleep 0.25
    done
    kill -9 "$daemon_pid" 2>/dev/null || true
    wait "$daemon_pid" 2>/dev/null || true
  fi
  # Docker stores some image layers with subordinate UID/GID ownership.
  # Remove the ephemeral data root from a matching rootless user namespace.
  if [[ -d "$base/data" ]]; then
    if ! rootlesskit rm -rf "$base/data"; then
      echo "Rootless image data could not be removed inside its user namespace." >&2
      status=1
    fi
  fi
  if [[ -d "$base" && "$base" == "$RUNNER_TEMP"/hsd.* ]]; then
    if ! rm -rf -- "$base"; then
      echo "Rootless temporary data directory could not be fully removed." >&2
      status=1
    fi
  fi
  if [[ -d "$socket_base" && "$socket_base" == /tmp/hsd.* ]]; then
    if ! rm -rf -- "$socket_base"; then
      echo "Rootless socket directory could not be fully removed." >&2
      status=1
    fi
  fi
  if [[ -n "${slirp_helper_dir:-}" ]]; then
    rm -rf -- "$slirp_helper_dir" || status=1
  fi
  exit "$status"
}
trap cleanup EXIT

# Containerd creates nested Unix sockets under the exec root. Deep runner
# paths can exceed the socket path limit, so keep runtime files under /tmp.
socket_base="$(mktemp -d /tmp/hsd.XXXXXXXX)"
mkdir -m 700 -p "$socket_base/run" "$socket_base/exec" "$base/data" "$base/config"
export XDG_RUNTIME_DIR="$socket_base/run"
export DOCKER_HOST="unix://$XDG_RUNTIME_DIR/docker.sock"
export DOCKER_CONFIG="$base/config"
export DOCKER_BUILDKIT=1
export BUILDKIT_PROGRESS=plain
unset DOCKER_CONTEXT

echo "Starting disposable rootless Docker daemon."
dockerd-rootless.sh \
  --host="$DOCKER_HOST" \
  --data-root="$base/data" \
  --exec-root="$socket_base/exec" \
  --storage-driver=overlay2 \
  --pidfile="$base/dockerd.pid" \
  >"$base/dockerd.log" 2>&1 &
daemon_pid=$!

ready=0
for _ in {1..90}; do
  if docker -H "$DOCKER_HOST" info >/dev/null 2>&1; then
    ready=1
    break
  fi
  kill -0 "$daemon_pid" 2>/dev/null || break
  sleep 1
done
if (( ready != 1 )); then
  echo "Rootless daemon did not start." >&2
  exit 1
fi
security_options="$(docker -H "$DOCKER_HOST" info --format '{{json .SecurityOptions}}')"
data_root="$(docker -H "$DOCKER_HOST" info --format '{{.DockerRootDir}}')"
if [[ "$security_options" != *rootless* || "$data_root" != "$base/data" ]]; then
  echo "Docker engine identity check failed. No image build was attempted." >&2
  exit 1
fi

echo "Verified rootless Docker with private socket and image storage."
case "$mode" in
  main)
    docker -H "$DOCKER_HOST" build -t "hookstride-prod-ci:$(git rev-parse --short=12 HEAD)" .
    ;;
  go-load|go-diagnostics|go-delivery-load|go-reliability-test)
    # Closed-loop benchmarks with fixture credentials and a
    # throwaway database. Nothing is routed to staging or external receivers.
    # Put the test binary in the PostgreSQL network namespace so the
    # fixture does not measure RootlessKit's port forwarding overhead.
    (
      cd dataplane
      CGO_ENABLED=0 go test -c -o "$base/go-intake.test" .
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
    load_status=0
    tests=(TestIntakeLatencyUnderTenantLoad TestManagedInboundStagingBenchmark)
    if [[ "$mode" == go-delivery-load ]]; then
      tests=(TestDeliveryWakeupAfterCommit TestDeliveryLatencyUnderConcurrentIntake)
    fi
    if [[ "$mode" == go-reliability-test ]]; then
      docker -H "$DOCKER_HOST" exec -e HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL \
        "$go_load_db" /tmp/go-intake.test -test.count=1 -test.run 'Test(DeadLetters|BulkReplay|DestinationCircuit|InboundConditions|InboundConcurrentDelivery|InboundTransform|MultiTenantReconciliationAfterProcessKill|DeliveryLeaseRecoveryAfterUnrecordedSuccess|DeliveryWorkerPollsExpiredLeaseWithoutWakeup|DeliveryProxyOutageLeavesRetryBudgetIntact|DeliveryWakeupAfterCommit|ProjectAdmission|SharedProjectRate|ProjectTokenBucket|FairWriter|DestinationPermit|DeliveryTransportColdWarm|DeliveryHTTPTrace|DestinationAdaptivePermit|DeliveryExtendedOutage)' -test.timeout=3m -test.v
      docker -H "$DOCKER_HOST" exec -e HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL \
        -e HOOKSTRIDE_OPEN_LOOP=1 "$go_load_db" /tmp/go-intake.test \
        -test.count=1 -test.run '^TestOpenLoop(ProjectIsolation|SevenProjectCapacity)$' -test.timeout=90s -test.v
      if [[ "$GITHUB_REF" == refs/heads/feature/go-sustained-intake-hardening || "$GITHUB_REF" == refs/heads/feature/go-batched-authorization ]]; then
        docker -H "$DOCKER_HOST" exec -e HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL \
          -e HOOKSTRIDE_OPEN_LOOP=1 -e HOOKSTRIDE_SUSTAINED_LOAD=1 "$go_load_db" /tmp/go-intake.test \
          -test.count=1 -test.run '^TestOpenLoopSustainedCapacity$' -test.timeout=120s -test.v
        docker -H "$DOCKER_HOST" exec -e HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL \
          -e HOOKSTRIDE_OPEN_LOOP=1 -e HOOKSTRIDE_EXPANDED_LOAD=1 "$go_load_db" /tmp/go-intake.test \
          -test.count=1 -test.run '^TestOpenLoopTwelveProjectCapacity$' -test.timeout=120s -test.v
        docker -H "$DOCKER_HOST" exec -e HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL \
          -e HOOKSTRIDE_OPEN_LOOP=1 -e HOOKSTRIDE_EXPANDED_LOAD=1 "$go_load_db" /tmp/go-intake.test \
          -test.count=1 -test.run '^TestOpenLoopSeventeenProjectCapacity$' -test.timeout=120s -test.v
      fi
      if [[ "$GITHUB_REF" == refs/heads/feature/go-extended-outage-recovery || "$GITHUB_REF" == refs/heads/feature/go-batched-authorization ]]; then
        docker -H "$DOCKER_HOST" exec -e HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL \
          -e HOOKSTRIDE_OUTAGE_STRESS=1 "$go_load_db" /tmp/go-intake.test \
          -test.count=1 -test.run '^TestDeliveryExtendedOutageStress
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
        -e HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL -e HOOKSTRIDE_INTAKE_LOAD=1 -e HOOKSTRIDE_DELIVERY_LOAD=1 \
        "$go_load_db" /tmp/go-intake.test -test.count=1 -test.run "^$test_name$" \
        -test.timeout=8m -test.v || load_status=1
    done
    exit "$load_status"
    ;;
  backend-dev)
    export COMPOSE_PROJECT_NAME="hookstride-ci-$GITHUB_RUN_ID"
    export DJANGO_SECRET_KEY='ci-only-not-a-real-password-and-please-change-for-deploy-1234567890'
    export DJANGO_ALLOWED_HOSTS='api-dev.example.com'
    export POSTGRES_PASSWORD='ci-only-docker-postgres-password'
    docker -H "$DOCKER_HOST" build \
      --label "org.opencontainers.image.source=https://github.com/$GITHUB_REPOSITORY" \
      --label "org.opencontainers.image.revision=$GITHUB_SHA" \
      -t hookstride-api-dev:ci .
    compose_started=1
    docker -H "$DOCKER_HOST" compose -f docker-compose.api-dev.yml up -d --wait --no-deps egress-proxy
    docker -H "$DOCKER_HOST" compose -f docker-compose.api-dev.yml exec -T egress-proxy squid -k parse
    docker -H "$DOCKER_HOST" run --rm --network "$COMPOSE_PROJECT_NAME"_egress \
      -e HOOKSTRIDE_API_DEV=1 -e WEBHOOK_EGRESS_PROXY=http://10.240.241.3:3128 \
      hookstride-api-dev:ci python deploy/egress/start_worker.py python -c 'print("Internal worker startup allowed")'
    gate_status=0
    docker -H "$DOCKER_HOST" run --rm --network "$COMPOSE_PROJECT_NAME"_default \
      -e HOOKSTRIDE_API_DEV=1 -e WEBHOOK_EGRESS_PROXY=http://10.240.241.3:3128 \
      hookstride-api-dev:ci python deploy/egress/start_worker.py python -c 'raise SystemExit("Unexpected external worker startup")' \
      || gate_status=$?
    if [[ "$gate_status" != 78 ]]; then
      echo "External worker startup did not fail closed with exit 78." >&2
      exit 1
    fi
    # Exercise the actual guard -> auto-restart -> deployment-hook sequence.
    # Separate startup/detach tests miss Docker's endpoint teardown race.
    docker -H "$DOCKER_HOST" network create --internal "$COMPOSE_PROJECT_NAME"_hook_backend >/dev/null
    hook_worker="$(docker -H "$DOCKER_HOST" create --restart unless-stopped \
      --network "$COMPOSE_PROJECT_NAME"_egress --ip 10.240.241.2 \
      --label "com.docker.compose.project=$COMPOSE_PROJECT_NAME" \
      --label com.docker.compose.service=worker \
      -e HOOKSTRIDE_API_DEV=1 -e WEBHOOK_EGRESS_PROXY=http://10.240.241.3:3128 \
      hookstride-api-dev:ci python deploy/egress/start_worker.py sleep 120)"
    docker -H "$DOCKER_HOST" network connect "$COMPOSE_PROJECT_NAME"_hook_backend "$hook_worker"
    docker -H "$DOCKER_HOST" network connect "$COMPOSE_PROJECT_NAME"_default "$hook_worker"
    docker -H "$DOCKER_HOST" start "$hook_worker" >/dev/null
    observed_restart=0
    for _ in {1..40}; do
      if [[ "$(docker -H "$DOCKER_HOST" inspect --format '{{.State.Restarting}}' "$hook_worker")" == true ]]; then
        observed_restart=1
        break
      fi
      sleep 0.1
    done
    [[ "$observed_restart" == 1 ]] || { echo 'Guard did not trigger automatic restart.' >&2; exit 1; }
    sh deploy/egress/enforce_worker_isolation.sh "$COMPOSE_PROJECT_NAME" --repair
    docker -H "$DOCKER_HOST" run --rm --network "$COMPOSE_PROJECT_NAME"_egress --ip 10.240.241.4 \
      hookstride-api-dev:ci python deploy/egress/smoke_check.py --unauthorized-client
    # Stop the test worker after disabling its restart policy. Combining
    # force removal with a restartable process can race RootlessKit teardown.
    docker -H "$DOCKER_HOST" update --restart=no "$hook_worker" >/dev/null
    docker -H "$DOCKER_HOST" stop --time 2 "$hook_worker" >/dev/null
    docker -H "$DOCKER_HOST" rm "$hook_worker" >/dev/null
    hook_worker=""
    if [[ "${HOOKSTRIDE_STAGE_GHCR_ENABLED:-false}" == true || "$GITHUB_REF" == refs/heads/ops/staging-ghcr ]]; then
      bash scripts/ci/staging-images.sh
    fi
    ;;
esac
echo "Hookstride $mode image and runtime checks passed on rootless Docker."
 -test.timeout=120s -test.v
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
        -e HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL -e HOOKSTRIDE_INTAKE_LOAD=1 -e HOOKSTRIDE_DELIVERY_LOAD=1 \
        "$go_load_db" /tmp/go-intake.test -test.count=1 -test.run "^$test_name$" \
        -test.timeout=8m -test.v || load_status=1
    done
    exit "$load_status"
    ;;
  backend-dev)
    export COMPOSE_PROJECT_NAME="hookstride-ci-$GITHUB_RUN_ID"
    export DJANGO_SECRET_KEY='ci-only-not-a-real-password-and-please-change-for-deploy-1234567890'
    export DJANGO_ALLOWED_HOSTS='api-dev.example.com'
    export POSTGRES_PASSWORD='ci-only-docker-postgres-password'
    docker -H "$DOCKER_HOST" build \
      --label "org.opencontainers.image.source=https://github.com/$GITHUB_REPOSITORY" \
      --label "org.opencontainers.image.revision=$GITHUB_SHA" \
      -t hookstride-api-dev:ci .
    compose_started=1
    docker -H "$DOCKER_HOST" compose -f docker-compose.api-dev.yml up -d --wait --no-deps egress-proxy
    docker -H "$DOCKER_HOST" compose -f docker-compose.api-dev.yml exec -T egress-proxy squid -k parse
    docker -H "$DOCKER_HOST" run --rm --network "$COMPOSE_PROJECT_NAME"_egress \
      -e HOOKSTRIDE_API_DEV=1 -e WEBHOOK_EGRESS_PROXY=http://10.240.241.3:3128 \
      hookstride-api-dev:ci python deploy/egress/start_worker.py python -c 'print("Internal worker startup allowed")'
    gate_status=0
    docker -H "$DOCKER_HOST" run --rm --network "$COMPOSE_PROJECT_NAME"_default \
      -e HOOKSTRIDE_API_DEV=1 -e WEBHOOK_EGRESS_PROXY=http://10.240.241.3:3128 \
      hookstride-api-dev:ci python deploy/egress/start_worker.py python -c 'raise SystemExit("Unexpected external worker startup")' \
      || gate_status=$?
    if [[ "$gate_status" != 78 ]]; then
      echo "External worker startup did not fail closed with exit 78." >&2
      exit 1
    fi
    # Exercise the actual guard -> auto-restart -> deployment-hook sequence.
    # Separate startup/detach tests miss Docker's endpoint teardown race.
    docker -H "$DOCKER_HOST" network create --internal "$COMPOSE_PROJECT_NAME"_hook_backend >/dev/null
    hook_worker="$(docker -H "$DOCKER_HOST" create --restart unless-stopped \
      --network "$COMPOSE_PROJECT_NAME"_egress --ip 10.240.241.2 \
      --label "com.docker.compose.project=$COMPOSE_PROJECT_NAME" \
      --label com.docker.compose.service=worker \
      -e HOOKSTRIDE_API_DEV=1 -e WEBHOOK_EGRESS_PROXY=http://10.240.241.3:3128 \
      hookstride-api-dev:ci python deploy/egress/start_worker.py sleep 120)"
    docker -H "$DOCKER_HOST" network connect "$COMPOSE_PROJECT_NAME"_hook_backend "$hook_worker"
    docker -H "$DOCKER_HOST" network connect "$COMPOSE_PROJECT_NAME"_default "$hook_worker"
    docker -H "$DOCKER_HOST" start "$hook_worker" >/dev/null
    observed_restart=0
    for _ in {1..40}; do
      if [[ "$(docker -H "$DOCKER_HOST" inspect --format '{{.State.Restarting}}' "$hook_worker")" == true ]]; then
        observed_restart=1
        break
      fi
      sleep 0.1
    done
    [[ "$observed_restart" == 1 ]] || { echo 'Guard did not trigger automatic restart.' >&2; exit 1; }
    sh deploy/egress/enforce_worker_isolation.sh "$COMPOSE_PROJECT_NAME" --repair
    docker -H "$DOCKER_HOST" run --rm --network "$COMPOSE_PROJECT_NAME"_egress --ip 10.240.241.4 \
      hookstride-api-dev:ci python deploy/egress/smoke_check.py --unauthorized-client
    # Stop the test worker after disabling its restart policy. Combining
    # force removal with a restartable process can race RootlessKit teardown.
    docker -H "$DOCKER_HOST" update --restart=no "$hook_worker" >/dev/null
    docker -H "$DOCKER_HOST" stop --time 2 "$hook_worker" >/dev/null
    docker -H "$DOCKER_HOST" rm "$hook_worker" >/dev/null
    hook_worker=""
    if [[ "${HOOKSTRIDE_STAGE_GHCR_ENABLED:-false}" == true || "$GITHUB_REF" == refs/heads/ops/staging-ghcr ]]; then
      bash scripts/ci/staging-images.sh
    fi
    ;;
esac
echo "Hookstride $mode image and runtime checks passed on rootless Docker."
 -test.timeout=120s -test.v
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
        -e HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL -e HOOKSTRIDE_INTAKE_LOAD=1 -e HOOKSTRIDE_DELIVERY_LOAD=1 \
        "$go_load_db" /tmp/go-intake.test -test.count=1 -test.run "^$test_name$" \
        -test.timeout=8m -test.v || load_status=1
    done
    exit "$load_status"
    ;;
  backend-dev)
    export COMPOSE_PROJECT_NAME="hookstride-ci-$GITHUB_RUN_ID"
    export DJANGO_SECRET_KEY='ci-only-not-a-real-password-and-please-change-for-deploy-1234567890'
    export DJANGO_ALLOWED_HOSTS='api-dev.example.com'
    export POSTGRES_PASSWORD='ci-only-docker-postgres-password'
    docker -H "$DOCKER_HOST" build \
      --label "org.opencontainers.image.source=https://github.com/$GITHUB_REPOSITORY" \
      --label "org.opencontainers.image.revision=$GITHUB_SHA" \
      -t hookstride-api-dev:ci .
    compose_started=1
    docker -H "$DOCKER_HOST" compose -f docker-compose.api-dev.yml up -d --wait --no-deps egress-proxy
    docker -H "$DOCKER_HOST" compose -f docker-compose.api-dev.yml exec -T egress-proxy squid -k parse
    docker -H "$DOCKER_HOST" run --rm --network "$COMPOSE_PROJECT_NAME"_egress \
      -e HOOKSTRIDE_API_DEV=1 -e WEBHOOK_EGRESS_PROXY=http://10.240.241.3:3128 \
      hookstride-api-dev:ci python deploy/egress/start_worker.py python -c 'print("Internal worker startup allowed")'
    gate_status=0
    docker -H "$DOCKER_HOST" run --rm --network "$COMPOSE_PROJECT_NAME"_default \
      -e HOOKSTRIDE_API_DEV=1 -e WEBHOOK_EGRESS_PROXY=http://10.240.241.3:3128 \
      hookstride-api-dev:ci python deploy/egress/start_worker.py python -c 'raise SystemExit("Unexpected external worker startup")' \
      || gate_status=$?
    if [[ "$gate_status" != 78 ]]; then
      echo "External worker startup did not fail closed with exit 78." >&2
      exit 1
    fi
    # Exercise the actual guard -> auto-restart -> deployment-hook sequence.
    # Separate startup/detach tests miss Docker's endpoint teardown race.
    docker -H "$DOCKER_HOST" network create --internal "$COMPOSE_PROJECT_NAME"_hook_backend >/dev/null
    hook_worker="$(docker -H "$DOCKER_HOST" create --restart unless-stopped \
      --network "$COMPOSE_PROJECT_NAME"_egress --ip 10.240.241.2 \
      --label "com.docker.compose.project=$COMPOSE_PROJECT_NAME" \
      --label com.docker.compose.service=worker \
      -e HOOKSTRIDE_API_DEV=1 -e WEBHOOK_EGRESS_PROXY=http://10.240.241.3:3128 \
      hookstride-api-dev:ci python deploy/egress/start_worker.py sleep 120)"
    docker -H "$DOCKER_HOST" network connect "$COMPOSE_PROJECT_NAME"_hook_backend "$hook_worker"
    docker -H "$DOCKER_HOST" network connect "$COMPOSE_PROJECT_NAME"_default "$hook_worker"
    docker -H "$DOCKER_HOST" start "$hook_worker" >/dev/null
    observed_restart=0
    for _ in {1..40}; do
      if [[ "$(docker -H "$DOCKER_HOST" inspect --format '{{.State.Restarting}}' "$hook_worker")" == true ]]; then
        observed_restart=1
        break
      fi
      sleep 0.1
    done
    [[ "$observed_restart" == 1 ]] || { echo 'Guard did not trigger automatic restart.' >&2; exit 1; }
    sh deploy/egress/enforce_worker_isolation.sh "$COMPOSE_PROJECT_NAME" --repair
    docker -H "$DOCKER_HOST" run --rm --network "$COMPOSE_PROJECT_NAME"_egress --ip 10.240.241.4 \
      hookstride-api-dev:ci python deploy/egress/smoke_check.py --unauthorized-client
    # Stop the test worker after disabling its restart policy. Combining
    # force removal with a restartable process can race RootlessKit teardown.
    docker -H "$DOCKER_HOST" update --restart=no "$hook_worker" >/dev/null
    docker -H "$DOCKER_HOST" stop --time 2 "$hook_worker" >/dev/null
    docker -H "$DOCKER_HOST" rm "$hook_worker" >/dev/null
    hook_worker=""
    if [[ "${HOOKSTRIDE_STAGE_GHCR_ENABLED:-false}" == true || "$GITHUB_REF" == refs/heads/ops/staging-ghcr ]]; then
      bash scripts/ci/staging-images.sh
    fi
    ;;
esac
echo "Hookstride $mode image and runtime checks passed on rootless Docker."
 -test.timeout=120s -test.v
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
        -e HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL -e HOOKSTRIDE_INTAKE_LOAD=1 -e HOOKSTRIDE_DELIVERY_LOAD=1 \
        "$go_load_db" /tmp/go-intake.test -test.count=1 -test.run "^$test_name$" \
        -test.timeout=8m -test.v || load_status=1
    done
    exit "$load_status"
    ;;
  backend-dev)
    export COMPOSE_PROJECT_NAME="hookstride-ci-$GITHUB_RUN_ID"
    export DJANGO_SECRET_KEY='ci-only-not-a-real-password-and-please-change-for-deploy-1234567890'
    export DJANGO_ALLOWED_HOSTS='api-dev.example.com'
    export POSTGRES_PASSWORD='ci-only-docker-postgres-password'
    docker -H "$DOCKER_HOST" build \
      --label "org.opencontainers.image.source=https://github.com/$GITHUB_REPOSITORY" \
      --label "org.opencontainers.image.revision=$GITHUB_SHA" \
      -t hookstride-api-dev:ci .
    compose_started=1
    docker -H "$DOCKER_HOST" compose -f docker-compose.api-dev.yml up -d --wait --no-deps egress-proxy
    docker -H "$DOCKER_HOST" compose -f docker-compose.api-dev.yml exec -T egress-proxy squid -k parse
    docker -H "$DOCKER_HOST" run --rm --network "$COMPOSE_PROJECT_NAME"_egress \
      -e HOOKSTRIDE_API_DEV=1 -e WEBHOOK_EGRESS_PROXY=http://10.240.241.3:3128 \
      hookstride-api-dev:ci python deploy/egress/start_worker.py python -c 'print("Internal worker startup allowed")'
    gate_status=0
    docker -H "$DOCKER_HOST" run --rm --network "$COMPOSE_PROJECT_NAME"_default \
      -e HOOKSTRIDE_API_DEV=1 -e WEBHOOK_EGRESS_PROXY=http://10.240.241.3:3128 \
      hookstride-api-dev:ci python deploy/egress/start_worker.py python -c 'raise SystemExit("Unexpected external worker startup")' \
      || gate_status=$?
    if [[ "$gate_status" != 78 ]]; then
      echo "External worker startup did not fail closed with exit 78." >&2
      exit 1
    fi
    # Exercise the actual guard -> auto-restart -> deployment-hook sequence.
    # Separate startup/detach tests miss Docker's endpoint teardown race.
    docker -H "$DOCKER_HOST" network create --internal "$COMPOSE_PROJECT_NAME"_hook_backend >/dev/null
    hook_worker="$(docker -H "$DOCKER_HOST" create --restart unless-stopped \
      --network "$COMPOSE_PROJECT_NAME"_egress --ip 10.240.241.2 \
      --label "com.docker.compose.project=$COMPOSE_PROJECT_NAME" \
      --label com.docker.compose.service=worker \
      -e HOOKSTRIDE_API_DEV=1 -e WEBHOOK_EGRESS_PROXY=http://10.240.241.3:3128 \
      hookstride-api-dev:ci python deploy/egress/start_worker.py sleep 120)"
    docker -H "$DOCKER_HOST" network connect "$COMPOSE_PROJECT_NAME"_hook_backend "$hook_worker"
    docker -H "$DOCKER_HOST" network connect "$COMPOSE_PROJECT_NAME"_default "$hook_worker"
    docker -H "$DOCKER_HOST" start "$hook_worker" >/dev/null
    observed_restart=0
    for _ in {1..40}; do
      if [[ "$(docker -H "$DOCKER_HOST" inspect --format '{{.State.Restarting}}' "$hook_worker")" == true ]]; then
        observed_restart=1
        break
      fi
      sleep 0.1
    done
    [[ "$observed_restart" == 1 ]] || { echo 'Guard did not trigger automatic restart.' >&2; exit 1; }
    sh deploy/egress/enforce_worker_isolation.sh "$COMPOSE_PROJECT_NAME" --repair
    docker -H "$DOCKER_HOST" run --rm --network "$COMPOSE_PROJECT_NAME"_egress --ip 10.240.241.4 \
      hookstride-api-dev:ci python deploy/egress/smoke_check.py --unauthorized-client
    # Stop the test worker after disabling its restart policy. Combining
    # force removal with a restartable process can race RootlessKit teardown.
    docker -H "$DOCKER_HOST" update --restart=no "$hook_worker" >/dev/null
    docker -H "$DOCKER_HOST" stop --time 2 "$hook_worker" >/dev/null
    docker -H "$DOCKER_HOST" rm "$hook_worker" >/dev/null
    hook_worker=""
    if [[ "${HOOKSTRIDE_STAGE_GHCR_ENABLED:-false}" == true || "$GITHUB_REF" == refs/heads/ops/staging-ghcr ]]; then
      bash scripts/ci/staging-images.sh
    fi
    ;;
esac
echo "Hookstride $mode image and runtime checks passed on rootless Docker."
