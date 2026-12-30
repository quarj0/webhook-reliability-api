#!/usr/bin/env bash
# Trusted CI: private rootless Docker or the local engine of a disposable GitHub-hosted VM.
# Never access the production Docker daemon.
set -Eeuo pipefail

mode="$1"
# Retain the scoped token only in this shell, not in the test environment.
production_registry_token="${HOOKSTRIDE_PROD_IMAGE_TOKEN:-}"
unset HOOKSTRIDE_PROD_IMAGE_TOKEN
export -n production_registry_token
if [[ -n "$production_registry_token" ]]; then
  if [[ "$mode" != production-isolation ||
        "${GITHUB_REPOSITORY:-}" != quarj0/webhook-reliability-api ||
        "${GITHUB_REF:-}" != refs/heads/main ||
        "${GITHUB_EVENT_NAME:-}" != push ||
        ! "${GITHUB_SHA:-}" =~ ^[a-f0-9]{40}$ ||
        ! "${GITHUB_RUN_ID:-}" =~ ^[1-9][0-9]{0,19}$ ||
        ! "${GITHUB_RUN_ATTEMPT:-}" =~ ^[1-9][0-9]{0,19}$ ||
        "$(git rev-parse --verify HEAD)" != "$GITHUB_SHA" ]]; then
    echo "Refusing to publish outside an exact production CI run." >&2
    exit 1
  fi
fi
case "$mode" in
  main|backend-dev|production-isolation|ops-postgres|organization-ci) ;;
  *) echo "Usage: $0 main|backend-dev|production-isolation|ops-postgres|organization-ci" >&2; exit 2 ;;
esac

# The builder is only invoked after a trusted branch push. Never build PR code
# on the persistent runner, even when a PR author is the repository owner.
if [[ "$GITHUB_EVENT_NAME" != push || "$GITHUB_REPOSITORY" != "quarj0/webhook-reliability-api" ]]; then
  echo "Refusing a container build for an untrusted event." >&2
  exit 1
fi
if [[ "$mode" == main && "$GITHUB_REF" != refs/heads/main ]] ||
   [[ "$mode" == backend-dev && "$GITHUB_REF" != refs/heads/backend-dev &&
      "$GITHUB_REF" != refs/heads/release/backend-dashboard-parity &&
      "$GITHUB_REF" != refs/heads/release/backend-dev-reconciliation ]]; then
  echo "Refusing to build from an unexpected branch." >&2
  exit 1
fi
if [[ "$mode" == production-isolation && "$GITHUB_REF" != refs/heads/main &&
      "$GITHUB_REF" != refs/heads/release/backend-intake-stability &&
      "$GITHUB_REF" != refs/heads/release/backend-dashboard-parity &&
      "$GITHUB_REF" != refs/heads/release/backend-dev-reconciliation &&
      "$GITHUB_REF" != refs/heads/release/production-dependency-gate &&
      "$GITHUB_REF" != refs/heads/feature/ops-console-resilience &&
      "$GITHUB_REF" != refs/heads/coder/production-tested-image-candidate &&
      "$GITHUB_REF" != refs/heads/fix/production-redis-dns &&
      "$GITHUB_REF" != refs/heads/fix/production-worker-isolation &&
      "$GITHUB_REF" != refs/heads/fix/rootless-ci-socket-path &&
      "$GITHUB_REF" != refs/heads/ops/neon-primary-migration &&
      "$GITHUB_REF" != refs/heads/ops/neon-idle-mode &&
      "$GITHUB_REF" != refs/heads/ops/ci-optimization &&
      "$GITHUB_REF" != refs/heads/ops/full-stack-graceful-drain &&
      "$GITHUB_REF" != refs/heads/review/main-schema-restore-constraint-equivalence-20261227 &&
      "$GITHUB_REF" != refs/heads/review/main-go-forward-verified-tls-20261227 &&
      "$GITHUB_REF" != refs/heads/review/main-dormant-dashboard-schema-20261229 ]]; then
  echo "Refusing production isolation tests from an unexpected branch." >&2
  exit 1
fi
if [[ "$mode" == ops-postgres && "$GITHUB_REF" != refs/heads/feature/ops-console-resilience &&
      "$GITHUB_REF" != refs/heads/main ]]; then
  echo "Refusing PostgreSQL stress tests from an unexpected branch." >&2
  exit 1
fi
if [[ "$mode" == organization-ci && "$GITHUB_REF" != refs/heads/backend-dev &&
      "$GITHUB_REF" != refs/heads/release/backend-dashboard-parity &&
      "$GITHUB_REF" != refs/heads/release/backend-dev-reconciliation ]]; then
  echo "Refusing organization acceptance outside its trusted branches." >&2
  exit 1
fi
if [[ "$mode" == organization-ci || "$mode" == backend-dev ]]; then
  [[ "${RUNNER_ENVIRONMENT:-}" == github-hosted ]] || exit 1
fi
# These exact one-off reviewed rehearsals are hosted and nonpublishing only.
if [[ ( "$GITHUB_REF" == refs/heads/review/main-schema-restore-constraint-equivalence-20261227 ||
        "$GITHUB_REF" == refs/heads/review/main-go-forward-verified-tls-20261227 ||
        "$GITHUB_REF" == refs/heads/review/main-dormant-dashboard-schema-20261229 ) &&
      "${RUNNER_ENVIRONMENT:-}" != github-hosted ]]; then
  echo "Reviewed rehearsal requires a disposable hosted VM." >&2
  exit 1
fi
hosted_rehearsal=0
if [[ "${RUNNER_ENVIRONMENT:-}" == github-hosted ]]; then
  # The hosted VM has no production Docker access. Branch rehearsal is
  # nonpublishing; only an exact main push may carry the scoped registry token.
  if [[ "${GITHUB_ACTIONS:-}" != true ||
        ! "${GITHUB_SHA:-}" =~ ^[a-f0-9]{40}$ ||
        ! "${GITHUB_RUN_ID:-}" =~ ^[1-9][0-9]{0,19}$ ||
        ! "${GITHUB_RUN_ATTEMPT:-}" =~ ^[1-9][0-9]{0,19}$ ||
        "$(git rev-parse --verify HEAD)" != "$GITHUB_SHA" ]]; then
    echo "Refusing hosted production build without exact CI identity." >&2
    exit 1
  fi
  if [[ "$mode" == production-isolation ]]; then
  case "$GITHUB_REF" in
    refs/heads/main)
      [[ -n "$production_registry_token" ]] || { echo "Main requires a scoped registry token." >&2; exit 1; }
      ;;
    refs/heads/release/backend-intake-stability|refs/heads/release/backend-dashboard-parity|refs/heads/release/backend-dev-reconciliation|refs/heads/ops/full-stack-graceful-drain|refs/heads/review/main-schema-restore-constraint-equivalence-20261227|refs/heads/review/main-go-forward-verified-tls-20261227|refs/heads/review/main-dormant-dashboard-schema-20261229)
      [[ -z "$production_registry_token" ]] || { echo "Branch rehearsal cannot publish." >&2; exit 1; }
      ;;
    *) echo "Hosted production build is not authorized for this branch." >&2; exit 1 ;;
  esac
  fi
  hosted_rehearsal=1
else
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

fi # persistent rootless runner prerequisites

umask 077
base="$(mktemp -d "$RUNNER_TEMP/hsd.XXXXXXXX")"
# Keep image layers on the runner filesystem, but use a private short path
# for Unix sockets (containerd's .ttrpc endpoint has a 104-byte limit).
runtime_base="$(mktemp -d /tmp/hsd.XXXXXXXX)" || {
  rmdir "$base"
  exit 1
}
export XDG_RUNTIME_DIR="$runtime_base/run"
export DOCKER_HOST="unix://$XDG_RUNTIME_DIR/docker.sock"
export DOCKER_CONFIG="$base/config"
export DOCKER_BUILDKIT=1
export BUILDKIT_PROGRESS=plain
unset DOCKER_CONTEXT

daemon_pid=""
compose_started=0
cleanup() {
  local status=$?
  trap - EXIT
  set +e
  if [[ -n "${go_load_db:-}" ]]; then
    docker -H "$DOCKER_HOST" rm -f -v "$go_load_db" >/dev/null 2>&1 || true
  fi
  if [[ -n "${ops_postgres:-}" ]]; then
    docker -H "$DOCKER_HOST" rm -f "$ops_postgres" >/dev/null 2>&1 || true
  fi
  if [[ -n "${hook_worker:-}" ]]; then
    docker -H "$DOCKER_HOST" rm -f "$hook_worker" >/dev/null 2>&1 || true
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
  if [[ "$runtime_base" == /tmp/hsd.* && -d "$runtime_base" && ! -L "$runtime_base" && -O "$runtime_base" ]]; then
    rm -rf -- "$runtime_base" || status=1
  fi
  if [[ -n "${slirp_helper_dir:-}" ]]; then
    rm -rf -- "$slirp_helper_dir" || status=1
  fi
  exit "$status"
}
trap cleanup EXIT

if (( hosted_rehearsal == 1 )); then
  mkdir -m 700 -p "$runtime_base/run" "$base/config"
  export DOCKER_HOST=unix:///var/run/docker.sock
  unset DOCKER_CONTEXT DOCKER_TLS_VERIFY DOCKER_CERT_PATH
  docker -H "$DOCKER_HOST" info >/dev/null
  echo "Verified local Docker engine on disposable hosted rehearsal VM."
else
mkdir -m 700 -p "$runtime_base/run" "$runtime_base/exec" "$base/data" "$base/config"

echo "Starting disposable rootless Docker daemon."
dockerd-rootless.sh \
  --host="$DOCKER_HOST" \
  --data-root="$base/data" \
  --exec-root="$runtime_base/exec" \
  --storage-driver=overlay2 \
  --pidfile="$runtime_base/dockerd.pid" \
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
fi
case "$mode" in
  organization-ci)
    source scripts/ci/organization-postgres-acceptance.sh
    ;;
  main)
    docker -H "$DOCKER_HOST" build -t "hookstride-prod-ci:$(git rev-parse --short=12 HEAD)" .
    ;;
  production-isolation)
    docker -H "$DOCKER_HOST" build \
      --label "org.opencontainers.image.source=https://github.com/quarj0/webhook-reliability-api" \
      --label "org.opencontainers.image.revision=$GITHUB_SHA" \
      -t hookstride-production-isolation:ci .
    docker -H "$DOCKER_HOST" build -f deploy/database/Dockerfile \
      --build-arg APP_IMAGE=hookstride-production-isolation:ci -t hookstride-database-ops:ci .
    python3 scripts/ci/production-isolation-runtime.py \
      --image hookstride-production-isolation:ci --ops-image hookstride-database-ops:ci
    if [[ -n "$production_registry_token" ]]; then
      registry=ghcr.io
      image="$registry/quarj0/hookstride-production-django"
      tag="ci-$GITHUB_SHA-$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT"
      printf '%s' "$production_registry_token" |
        docker -H "$DOCKER_HOST" login "$registry" --username "$GITHUB_ACTOR" --password-stdin
      unset production_registry_token
      docker -H "$DOCKER_HOST" tag hookstride-production-isolation:ci "$image:$tag"
      docker -H "$DOCKER_HOST" push "$image:$tag" > "$base/production-push.log"
      docker -H "$DOCKER_HOST" logout "$registry" >/dev/null
      python3 scripts/ci/production_candidate.py \
        "$base/production-push.log" "$RUNNER_TEMP/hookstride-production-candidate.json"
      echo "Published the runtime-tested Django image by digest; production was not changed."
    fi
    ;;
  ops-postgres)
    # A fresh local database, isolated by the verified private rootless socket.
    # No deployment, no production credentials, no host Docker socket.
    password="$(openssl rand -hex 24)"
    ops_postgres="$(docker -H "$DOCKER_HOST" run --rm -d \
      --memory=768m --cpus=2 -p 127.0.0.1::5432 \
      -e POSTGRES_USER=ops_ci -e POSTGRES_DB=ops_ci \
      -e POSTGRES_PASSWORD="$password" postgres:18)"
    ready=0
    for _ in {1..60}; do
      if docker -H "$DOCKER_HOST" exec "$ops_postgres" pg_isready -U ops_ci -d ops_ci >/dev/null; then
        ready=1
        break
      fi
      sleep 1
    done
    [[ "$ready" == 1 ]] || { echo "Disposable database failed to become ready." >&2; exit 1; }
    address="$(docker -H "$DOCKER_HOST" port "$ops_postgres" 5432/tcp)"
    [[ "$address" =~ ^127\.0\.0\.1:([0-9]+)$ ]] || { echo "Unsafe database binding." >&2; exit 1; }
    port="${BASH_REMATCH[1]}"
    export DJANGO_DEBUG=1 HOOKSTRIDE_API_DEV=0 CACHE_URL=""
    unset POSTGRES_HOST POSTGRES_CONNECT_HOSTADDR POSTGRES_CONNECT_PORT
    export DATABASE_URL="postgresql://ops_ci:$password@127.0.0.1:$port/ops_ci?sslmode=disable"
    export POSTGRES_CONN_MAX_AGE=0
    uv run python -c 'import django,os; os.environ.setdefault("DJANGO_SETTINGS_MODULE","config.settings"); django.setup(); from django.db import connection; assert connection.vendor == "postgresql" and connection.settings_dict["HOST"] == "127.0.0.1" and connection.settings_dict["NAME"] == "ops_ci"'
    uv run pytest -q tests/test_operator_dashboard.py tests/test_support_scope_stress.py \
      tests/test_support_system.py -k 'concurrent or human_queue_stress or human_unread or unscoped_human or staff_paths_reject or ops_transfer or support_report_counts or go_delivery_bridge or announcement_publish or recovery_triage or authorization_randomized or reply_channel_matrix or historical_credentials_redacted or ops_desk_rate_limit_outage or ops_desk_key_service_unavailable'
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
    docker -H "$DOCKER_HOST" rm -f "$hook_worker" >/dev/null
    hook_worker=""
    bash scripts/ci/staging-images.sh
    ;;
esac
echo "Hookstride $mode image and runtime checks passed."
