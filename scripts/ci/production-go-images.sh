#!/usr/bin/env bash
# Disposable hosted CI only; never access the production host or its database.
set -Eeuo pipefail
umask 077
mode="${1:-}"
[[ "$mode" == rehearse || "$mode" == publish ]]
[[ "${RUNNER_ENVIRONMENT:-}" == github-hosted && "${GITHUB_ACTIONS:-}" == true ]]
[[ "${GITHUB_REPOSITORY:-}" == quarj0/webhook-reliability-api ]]
[[ "${GITHUB_SHA:-}" =~ ^[a-f0-9]{40}$ ]]
[[ "${GITHUB_RUN_ID:-}" =~ ^[1-9][0-9]{0,19}$ ]]
[[ "${GITHUB_RUN_ATTEMPT:-}" =~ ^[1-9][0-9]{0,19}$ ]]
[[ "$(git rev-parse --verify HEAD)" == "$GITHUB_SHA" ]]
token="${HOOKSTRIDE_GO_IMAGE_TOKEN:-}"
unset HOOKSTRIDE_GO_IMAGE_TOKEN
export -n token
if [[ "$mode" == publish ]]; then
  [[ "$GITHUB_EVENT_NAME" == push && "$GITHUB_REF" == refs/heads/main && -n "$token" ]]
else
  [[ -z "$token" ]]
fi
work="$(mktemp -d "$RUNNER_TEMP/go-images.XXXXXXXX")"
export DOCKER_CONFIG="$work/config"
mkdir -m 700 "$DOCKER_CONFIG"
unset DOCKER_CONTEXT
export DOCKER_HOST=unix:///var/run/docker.sock
cleanup() {
  local status=$?
  trap - EXIT
  if [[ -n "${staged_probe:-}" ]]; then docker rm -f "$staged_probe" >/dev/null 2>&1 || true; fi
  if [[ -n "${probe:-}" ]]; then docker rm -f "$probe" >/dev/null 2>&1 || true; fi
  if [[ -n "${egress:-}" ]]; then docker rm -f "$egress" >/dev/null 2>&1 || true; fi
  if [[ -n "${api:-}" ]]; then docker rm -f "$api" >/dev/null 2>&1 || true; fi
  if [[ -n "${worker:-}" ]]; then docker rm -f "$worker" >/dev/null 2>&1 || true; fi
  if [[ -n "${db:-}" ]]; then docker rm -f -v "$db" >/dev/null 2>&1 || true; fi
  if [[ -n "${network:-}" ]]; then docker network rm "$network" >/dev/null 2>&1 || true; fi
  docker logout ghcr.io >/dev/null 2>&1 || true
  rm -rf -- "$work"
  exit "$status"
}
trap cleanup EXIT
prefix=ghcr.io/quarj0/hookstride-production
tag="ci-$GITHUB_SHA-$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT"
go_image="$prefix-go:$tag-go"
egress_image="$prefix-go-egress:$tag-go_egress"
labels=(--label "org.opencontainers.image.source=https://github.com/$GITHUB_REPOSITORY" --label "org.opencontainers.image.revision=$GITHUB_SHA")
docker build "${labels[@]}" -t "$go_image" ./dataplane
docker build "${labels[@]}" -t "$egress_image" -f deploy/egress/Dockerfile.go-production .
for image in "$go_image" "$egress_image"; do
  [[ "$(docker image inspect --format '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$image")" == "$GITHUB_SHA" ]]
done
# Exercise the actual immutable candidates, not a separately compiled executable.
[[ "$(docker image inspect --format '{{.Config.User}}' "$go_image")" == 65532:65532 ]]
docker run --rm --network none --entrypoint squid "$egress_image" -k parse
status=0
output="$(docker run --rm --network none "$go_image" serve-public-ingress 2>&1)" || status=$?
[[ "$status" == 1 && "$output" == *"HOOKSTRIDE_DATA_PLANE_DATABASE_URL is required"* ]]
# Verify the exact scratch image can handle TERM without a shell or Python.
network="hs-go-ci-$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT"
# Match the real proxy's worker source ACL. No public uplink is attached to
# this disposable fixture; all requests below terminate within this bridge.
docker network create --internal --subnet 10.240.247.0/29 "$network" >/dev/null
egress="$(docker run -d --network "$network" --network-alias fixture-proxy "$egress_image")"
probe="$(docker run -d --network "$network" --network-alias fixture-serving-probe \
  --network-alias private-receiver.example \
  --label com.docker.compose.project=hookstride-go-production \
  --label com.docker.compose.service=go-destination-probe \
  --read-only --cap-drop ALL --security-opt no-new-privileges:true \
  --restart unless-stopped \
  -e HOOKSTRIDE_GO_DESTINATION_PROBE_SERVICE_TOKEN="whprobe_$(printf '%064d' 1)" \
  -e HOOKSTRIDE_GO_DELIVERY_EGRESS_PROXY=http://fixture-proxy:3128 "$go_image" serve-probes)"
ready=0
for _ in {1..30}; do
  if docker logs "$probe" 2>&1 | grep -Fq "Go destination probe shutdown handler installed" &&
     docker exec "$probe" /hookstride-data-plane check-signal-ready >/dev/null 2>&1 &&
     docker exec "$probe" /hookstride-data-plane check-probe-health >/dev/null 2>&1; then
    ready=1; break
  fi
  sleep 1
done
if [[ "$ready" != 1 ]]; then
  echo "Probe fixture did not establish shutdown readiness." >&2
  docker inspect --format 'status={{.State.Status}} exit={{.State.ExitCode}}' "$probe" >&2
  docker logs "$probe" >&2
  if [[ "$(docker inspect --format '{{.State.Running}}' "$probe")" == true ]]; then
    docker exec "$probe" /hookstride-data-plane check-signal-ready || true
  fi
  exit 1
fi
# Verify actual proxy enforcement, not just squid -k parse. The otherwise
# valid DNS name resolves to the probe's private address. From the same
# permitted network namespace, demand Squid's explicit ACL denial rather
# than treating a connection failure or timeout as evidence of filtering.
ready=0
for _ in {1..30}; do
  if docker exec "$egress" squid -k check >/dev/null 2>&1; then ready=1; break; fi
  sleep 1
done
if [[ "$ready" != 1 ]]; then
  docker logs "$egress" >&2
  exit 1
fi
docker run --rm -i --network "container:$probe" --entrypoint bash postgres:18 -seu <<'BASH'
  set -o pipefail
  address="$(getent ahostsv4 private-receiver.example | awk 'NR==1 {print $1}')"
  [[ "$address" =~ ^10\.240\.247\.[2-6]$ ]]
  exec 3<>/dev/tcp/fixture-proxy/3128
  printf "CONNECT private-receiver.example:443 HTTP/1.1\r\nHost: private-receiver.example:443\r\nConnection: close\r\n\r\n" >&3
  IFS= read -r -t 5 status <&3
  [[ "$status" == *" 403 "* ]]
  denied=0
  while IFS= read -r -t 5 header <&3; do
    header="${header%$'\r'}"
    [[ -n "$header" ]] || break
    if [[ "${header,,}" == "x-squid-error: err_access_denied "* ]]; then denied=1; fi
  done
  [[ "$denied" == 1 ]]
  exec 3>&-
  # The public-facing Go probe must also refuse the same DNS-resolved private
  # destination, through this exact proxy. An unavailable tunnel is not a
  # successful destination reachability result.
  token="whprobe_$(printf "%064d" 1)"
  body='{"url":"https://private-receiver.example/"}'
  exec 4<>/dev/tcp/127.0.0.1/8088
  printf "POST /api/v1/destination-probes/delegated/ HTTP/1.1\r\nHost: localhost\r\nAuthorization: Bearer %s\r\nX-Hookstride-Project: 00000000-0000-4000-8000-000000000001\r\nContent-Type: application/json\r\nContent-Length: %s\r\nConnection: close\r\n\r\n%s" "$token" "${#body}" "$body" >&4
  IFS= read -r -t 8 status <&4
  response="$(timeout 8 cat <&4)"
  # The probe represents a policy denial as reachable=false rather than a
  # service outage. Require that result, not just an arbitrary error.
  [[ "$status" == *" 200 "* && "$response" == *'"reachable":false'* ]]
  exec 4>&-
  echo "PASS: real production proxy blocked a DNS-resolved private receiver and Go probe failed closed"
BASH
# Reuse the actual host lifecycle adapter on this disposable runner only.
staged_probe="hookstride-prod-managed-go-destination-probe-${GITHUB_SHA:0:7}"
PYTHONPATH=scripts/ops python3 - "$probe" "$go_image" "$GITHUB_SHA" "$work" <<'PY'
import subprocess
import sys
import time
from pathlib import Path

from production_full_stack_docker import DockerEngine

old_id, image, revision, directory = sys.argv[1:]
signals = Path(directory) / "signals"
signals.mkdir(mode=0o700)
engine = DockerEngine("hookstride-go-production", signal_dir=signals)
old = engine.inspect(old_id)
image_id = engine.image(image)["Id"]
candidate = engine.create_ingress_peer("go-destination-probe", old, image, image_id, revision)
engine.start_ingress_peer("go-destination-probe", candidate, old_id, image_id, revision)
for _ in range(30):
    ready = subprocess.run(
        ["docker", "exec", candidate, "/hookstride-data-plane", "check-probe-health"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
    )
    if engine.term_ready(candidate) and ready.returncode == 0:
        break
    time.sleep(1)
else:
    raise RuntimeError("Staged probe never became signal-ready")
assert engine.inspect(old_id)["State"]["Running"] is True
assert engine.inspect(candidate)["State"]["Running"] is True
engine.stop("go-destination-probe", candidate)
assert engine.inspect(old_id)["State"]["Running"] is True
assert engine.inspect(candidate)["State"]["ExitCode"] == 0
print("PASS: real ingress candidate staged and drained without stopping serving peer")
PY
docker rm "$staged_probe" >/dev/null
unset staged_probe
docker update --restart no "$probe" >/dev/null
docker kill --signal TERM "$probe" >/dev/null
[[ "$(timeout 20s docker wait "$probe")" == 0 ]]
docker rm "$probe" >/dev/null
unset probe
password="$(openssl rand -hex 24)"
db="$(docker run -d --network "$network" --network-alias fixture-db -e POSTGRES_PASSWORD="$password" -e POSTGRES_DB=fixture postgres:18)"
ready=0
for _ in {1..60}; do
  if docker exec "$db" pg_isready -h 127.0.0.1 -U postgres -d fixture >/dev/null; then ready=1; break; fi
  sleep 1
done
[[ "$ready" == 1 ]]
# Match production: the application/schema owner can create schemas but cannot
# create roles. Role administration stays on the separate fixture administrator.
owner_password="$(openssl rand -hex 24)"
docker exec "$db" psql -X -U postgres -d fixture -v ON_ERROR_STOP=1 \
  -c "CREATE ROLE fixture_owner LOGIN NOSUPERUSER NOCREATEROLE NOCREATEDB NOINHERIT NOREPLICATION NOBYPASSRLS PASSWORD '$owner_password'" \
  -c 'REVOKE CONNECT ON DATABASE fixture FROM PUBLIC' \
  -c 'GRANT CONNECT, CREATE ON DATABASE fixture TO fixture_owner' \
  -c 'GRANT USAGE, CREATE ON SCHEMA public TO fixture_owner'
owner_sql() {
  docker exec -e "PGPASSWORD=$owner_password" -i "$db" psql -X -h 127.0.0.1 \
    -U fixture_owner -d fixture -v ON_ERROR_STOP=1 "$@"
}
[[ "$(owner_sql -Atc "SELECT NOT (rolcreaterole OR rolsuper) FROM pg_roles WHERE rolname = current_user")" == t ]]
docker run --rm --network "$network" -e HOOKSTRIDE_DATA_PLANE_DATABASE_URL="postgresql://fixture_owner:$owner_password@fixture-db:5432/fixture?sslmode=disable" "$go_image" init-schema
[[ "$(docker exec "$db" psql -X -U postgres -d fixture -Atc "SELECT to_regclass('hookstride_data.events') IS NOT NULL")" == t ]]
# Rehearse the production worker using a real, restricted SQL login and TLS.
# The fixture is empty, on a disposable internal network, with no tenant
# credentials or permission to deliver to the public internet.
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj /CN=fixture-db \
  -addext subjectAltName=DNS:fixture-db -keyout "$work/server.key" -out "$work/server.crt" >/dev/null 2>&1
chmod 0444 "$work/server.crt"
docker cp "$work/server.crt" "$db:/tmp/hs-server.crt"
docker cp "$work/server.key" "$db:/tmp/hs-server.key"
docker exec -u 0 "$db" sh -c 'chown postgres:postgres /tmp/hs-server.crt /tmp/hs-server.key && chmod 0600 /tmp/hs-server.key'
docker exec "$db" psql -X -U postgres -d fixture -v ON_ERROR_STOP=1 \
  -c "ALTER SYSTEM SET ssl_cert_file = '/tmp/hs-server.crt'" \
  -c "ALTER SYSTEM SET ssl_key_file = '/tmp/hs-server.key'" \
  -c "ALTER SYSTEM SET ssl = on"
docker restart "$db" >/dev/null
ready=0
for _ in {1..60}; do
  if docker exec "$db" pg_isready -h 127.0.0.1 -U postgres -d fixture >/dev/null; then ready=1; break; fi
  sleep 1
done
[[ "$ready" == 1 ]]
# The worker/API image checks run here; the separate shared-database job
# installs real Django migrations and exercises publication. Give this empty
# image fixture the source relations and column types needed by the exact
# production bootstrap, rather than weakening its shared-database guard.
owner_sql <<'SQL'
CREATE TABLE public.webhooks_account (
    id uuid PRIMARY KEY, is_active boolean NOT NULL
);
CREATE TABLE public.webhooks_project (
    id uuid PRIMARY KEY, account_id uuid NOT NULL REFERENCES public.webhooks_account(id),
    is_active boolean NOT NULL, django_admission_epoch uuid,
    environment varchar(10) NOT NULL DEFAULT 'production'
);
CREATE TABLE public.billing_workspacegoallocation (
    id uuid PRIMARY KEY, workspace_id uuid NOT NULL REFERENCES public.webhooks_account(id),
    epoch bigint NOT NULL, target_id uuid, month date NOT NULL, source varchar(4) NOT NULL,
    expires_at timestamptz NOT NULL, units bigint NOT NULL, project_ids jsonb NOT NULL,
    refund_seal_requested_at timestamptz, consumed bigint, subscription_id uuid
);
-- Empty source shapes for the new isolated private-read startup proof only.
CREATE TABLE public.controlplane_projectsubscription (
    id uuid PRIMARY KEY, project_id uuid NOT NULL, plan_code text NOT NULL,
    status text NOT NULL, provider text NOT NULL, current_period_end timestamptz
);
CREATE TABLE public.controlplane_projectsubscriptionsecurityepoch (
    subscription_id uuid PRIMARY KEY, epoch uuid NOT NULL
);
SQL
target="$(docker exec "$db" psql -X -U postgres -d fixture -Atc 'SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton')"
sh deploy/go-production/render-fleet-bootstrap.sh fixture "$target" --create-roles > "$work/fleet-roles.sql"
sh deploy/go-production/render-fleet-bootstrap.sh fixture "$target" --precreated-roles > "$work/fleet-owner.sql"
admin_sql() { docker exec -i "$db" psql -X -U postgres -d fixture -v ON_ERROR_STOP=1 "$@"; }
# The owner cannot create the logins; missing, partial and dirty sets cannot
# reach the schema mutation. The admin cannot execute the owner phase.
if owner_sql < "$work/fleet-roles.sql"; then exit 1; fi
if owner_sql < "$work/fleet-owner.sql"; then exit 1; fi
admin_sql -c 'CREATE ROLE hookstride_prod_go_api LOGIN NOINHERIT'
if admin_sql < "$work/fleet-roles.sql"; then exit 1; fi
if owner_sql < "$work/fleet-owner.sql"; then exit 1; fi
admin_sql -c 'DROP ROLE hookstride_prod_go_api'
admin_sql < "$work/fleet-roles.sql"
[[ "$(admin_sql -Atc "SELECT has_database_privilege('hookstride_prod_go_api','fixture','CONNECT') AND has_database_privilege('hookstride_prod_go_worker','fixture','CONNECT') AND has_database_privilege('hookstride_prod_go_publisher','fixture','CONNECT') AND NOT has_database_privilege('hookstride_prod_go_legacy','fixture','CONNECT')")" == t ]]
if admin_sql < "$work/fleet-roles.sql"; then exit 1; fi
if admin_sql < "$work/fleet-owner.sql"; then exit 1; fi
admin_sql -c 'GRANT SELECT ON public.webhooks_project TO hookstride_prod_go_api'
if owner_sql < "$work/fleet-owner.sql"; then exit 1; fi
admin_sql -c 'REVOKE SELECT ON public.webhooks_project FROM hookstride_prod_go_api'
admin_sql -c 'GRANT CREATE ON DATABASE fixture TO hookstride_prod_go_api'
if owner_sql < "$work/fleet-owner.sql"; then exit 1; fi
admin_sql -c 'REVOKE CREATE ON DATABASE fixture FROM hookstride_prod_go_api'
admin_sql -c 'GRANT CONNECT ON DATABASE fixture TO hookstride_prod_go_api WITH GRANT OPTION'
if owner_sql < "$work/fleet-owner.sql"; then exit 1; fi
admin_sql -c 'REVOKE GRANT OPTION FOR CONNECT ON DATABASE fixture FROM hookstride_prod_go_api'
admin_sql -c 'GRANT fixture_owner TO hookstride_prod_go_api'
if owner_sql < "$work/fleet-owner.sql"; then exit 1; fi
admin_sql -c 'REVOKE fixture_owner FROM hookstride_prod_go_api'
admin_sql -c 'GRANT hookstride_prod_go_worker TO fixture_owner'
if owner_sql < "$work/fleet-owner.sql"; then exit 1; fi
admin_sql -c 'REVOKE hookstride_prod_go_worker FROM fixture_owner'
[[ "$(admin_sql -Atc "SELECT to_regclass('hookstride_data.compatible_delivery_logins') IS NULL")" == t ]]
owner_sql < "$work/fleet-owner.sql"
if owner_sql < "$work/fleet-owner.sql"; then exit 1; fi
[[ "$(owner_sql -Atc "SELECT NOT (rolcreaterole OR rolsuper) FROM pg_roles WHERE rolname = current_user")" == t ]]
echo "PASS: split administrator/schema-owner bootstrap rejects partial roles and existing grants/memberships"
# Use a real restricted publisher session with PUBLIC CONNECT revoked; the
# worker and API logins below also authenticate over verified TLS.
publisher_password="$(openssl rand -hex 24)"
admin_sql -c "ALTER ROLE hookstride_prod_go_publisher PASSWORD '$publisher_password'"
[[ "$(docker exec -e "PGPASSWORD=$publisher_password" -e PGHOST=fixture-db -e PGHOSTADDR=127.0.0.1 -e PGSSLMODE=verify-full -e PGSSLROOTCERT=/tmp/hs-server.crt "$db" psql -X -w -U hookstride_prod_go_publisher -d fixture -Atc "SELECT current_user=session_user AND session_user='hookstride_prod_go_publisher' AND (SELECT ssl FROM pg_stat_ssl WHERE pid=pg_backend_pid())")" == t ]]
unset publisher_password
echo "PASS: exact restricted publisher connects via TLS with PUBLIC CONNECT revoked"
worker_password="$(openssl rand -hex 24)"
docker exec "$db" psql -X -U postgres -d fixture -v ON_ERROR_STOP=1 \
  -c "ALTER ROLE hookstride_prod_go_worker PASSWORD '$worker_password'"
worker_args=(
  --network "$network" --read-only --cap-drop ALL --security-opt no-new-privileges:true
  -v "$work/server.crt:/run/hookstride-db/ca.crt:ro"
  -e HOOKSTRIDE_GO_REQUIRE_DELIVERY_AUTHORITY=1
  -e HOOKSTRIDE_GO_DELIVERY_AUTHORITY_EPOCH=1
  -e HOOKSTRIDE_GO_REQUIRE_ISOLATED_WORKER=1
  -e HOOKSTRIDE_GO_DELIVERY_CONFIG_KEY="$(openssl rand -base64 32)"
  -e HOOKSTRIDE_GO_DELIVERY_EGRESS_PROXY=http://fixture-proxy:3128
)
worker_dsn="postgresql://hookstride_prod_go_worker:$worker_password@fixture-db:5432/fixture"
wrong_target=00000000-0000-0000-0000-000000000001
if [[ "$wrong_target" == "$target" ]]; then wrong_target=00000000-0000-0000-0000-000000000002; fi
for failure in wrong-target plaintext; do
  probe_target="$target"
  probe_dsn="$worker_dsn?sslmode=verify-full&sslrootcert=/run/hookstride-db/ca.crt"
  if [[ "$failure" == wrong-target ]]; then probe_target="$wrong_target"; else probe_dsn="$worker_dsn?sslmode=disable"; fi
  worker="$(docker run -d "${worker_args[@]}" -e HOOKSTRIDE_GO_FLEET_TARGET_ID="$probe_target" \
    -e HOOKSTRIDE_DATA_PLANE_DATABASE_URL="$probe_dsn" "$go_image" deliver-production-fleet)"
  [[ "$(timeout 20s docker wait "$worker")" == 1 ]]
  docker logs "$worker" 2>&1 | grep -Fq 'production Go worker database binding is unavailable'
  docker rm "$worker" >/dev/null
  unset worker
done
worker="$(docker run -d "${worker_args[@]}" -e HOOKSTRIDE_GO_FLEET_TARGET_ID="$target" \
  -e HOOKSTRIDE_DATA_PLANE_DATABASE_URL="$worker_dsn?sslmode=verify-full&sslrootcert=/run/hookstride-db/ca.crt" \
  "$go_image" deliver-production-fleet)"
ready=0
for _ in {1..30}; do
  if docker exec "$worker" /hookstride-data-plane check-fleet-worker >/dev/null 2>&1; then ready=1; break; fi
  sleep 1
done
if [[ "$ready" != 1 ]]; then
  docker logs "$worker" >&2
  exit 1
fi
docker kill --signal TERM "$worker" >/dev/null
[[ "$(timeout 30s docker wait "$worker")" == 0 ]]
docker rm "$worker" >/dev/null
unset worker worker_password worker_dsn worker_args probe_dsn
echo "PASS: production worker rejects wrong target/plaintext; restricted TLS worker becomes ready and drains"
# Exercise the production API binary with its real TLS runtime login. A
# deliberately broadened grant must revoke readiness without a restart.
owner_sql < scripts/ci/rehearse-production-api-image.sql
# Synthetic image DB only. New binary requires the full exact V3 inventory.
for source in dataplane/production_timing_history_v2_draft.sql \
    dataplane/production_delivery_security_posture_draft.sql \
    dataplane/production_dashboard_reads_v3_draft.sql \
    dataplane/production_dashboard_reads_v3_activation.sql; do
  owner_sql < "$source"
done
unset owner_password
api_password="$(openssl rand -hex 24)"
docker exec "$db" psql -X -U postgres -d fixture -v ON_ERROR_STOP=1 \
  -c "ALTER ROLE hookstride_prod_go_api PASSWORD '$api_password'"
api_dsn="postgresql://hookstride_prod_go_api:$api_password@fixture-db:5432/fixture?sslmode=verify-full&sslrootcert=/run/hookstride-db/ca.crt"
api="$(docker run -d --network "$network" --read-only --cap-drop ALL --security-opt no-new-privileges:true \
    -v "$work/server.crt:/run/hookstride-db/ca.crt:ro" \
    -e HOOKSTRIDE_GO_FLEET_TARGET_ID="$target" -e HOOKSTRIDE_GO_INBOUND_CONFIG_KEY="AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8=" \
    -e HOOKSTRIDE_GO_PUBLIC_API_ENABLED=1 -e HOOKSTRIDE_DATA_PLANE_DATABASE_URL="$api_dsn" \
    "$go_image" serve-production-ingress)"
ready=0
for _ in {1..30}; do
  if docker exec "$api" /hookstride-data-plane check-health >/dev/null 2>&1; then ready=1; break; fi
  sleep 1
done
if [[ "$ready" != 1 ]]; then docker logs "$api" >&2; exit 1; fi
# Test the real HTTP handler -> restricted TLS SQL login -> durable receipt
# boundary, using only the disposable network and known fixture credentials.
raw_inbound='{"id":"fixture-native-event","type":"fixture.received","data":{"value":1}}'
stamp="$(date +%s)"
signature="$(printf '%s' "$stamp.$raw_inbound" | openssl dgst -sha256 -hmac ci-fixture-only-provider-secret | awk '{print $NF}')"
raw_standard='{"id":"unrelated-body-id","type":"fixture.received","data":{"value":1}}'
raw_standard_conflict='{"id":"unrelated-body-id","type":"fixture.received","data":{"value":2}}'
std_signature() { printf '%s' "$1.$stamp.$2" | openssl dgst -sha256 -hmac '11111111111111111111111111111111' -binary | openssl base64 -A; }
std_one="$(std_signature fixture-standard-1 "$raw_standard")"
std_two="$(std_signature fixture-standard-2 "$raw_standard")"
std_conflict="$(std_signature fixture-standard-1 "$raw_standard_conflict")"

docker run --rm -i --network "container:$api" --entrypoint bash \
  -e RAW_INBOUND="$raw_inbound" -e SIGNATURE="$signature" -e STAMP="$stamp" \
  -e RAW_STANDARD="$raw_standard" -e RAW_STANDARD_CONFLICT="$raw_standard_conflict" \
  -e STD_ONE="$std_one" -e STD_TWO="$std_two" -e STD_CONFLICT="$std_conflict" postgres:18 -seu <<'API_HTTP'
  set -o pipefail
  request() {
    local method="$1" path="$2" expected="$3" body="$4"; shift 4
    local status response header size=""
    exec 3<>/dev/tcp/127.0.0.1/8088
    printf '%s %s HTTP/1.1\r\nHost: fixture\r\nConnection: close\r\nContent-Type: application/json\r\nContent-Length: %s\r\n' "$method" "$path" "${#body}" >&3
    for header in "$@"; do printf '%s\r\n' "$header" >&3; done
    printf '\r\n%s' "$body" >&3
    IFS= read -r -t 10 status <&3
    # Do not wait for EOF: a server that rejects authentication before
    # consuming the body can reset the connection after its complete response.
    while IFS= read -r -t 10 header <&3; do
      header="${header%$'\r'}"
      [[ -n "$header" ]] || break
      if [[ "${header,,}" == 'content-length: '* ]]; then size="${header#*: }"; fi
    done
    printf '%s %s -> %s\n' "$method" "$path" "$status"
    [[ "$size" =~ ^[0-9]+$ && "$size" -le 65536 ]]
    response=""
    if [[ "$size" -gt 0 ]]; then IFS= read -r -t 10 -N "$size" response <&3; fi
    exec 3>&- 3<&-
    if [[ "$status" != *" $expected "* ]]; then printf '%s\n%s\n' "$status" "$response" >&2; exit 1; fi
  }
  key='Authorization: Bearer whrk_ci_fixture_only'
  body='{"endpoint":"22000000-0000-4000-8000-000000000001","event_type":"fixture.sent","payload":{"value":1}}'
  request POST /api/v2/events/ 201 "$body" "$key" 'Idempotency-Key: fixture-http'
  request POST /api/v2/events/ 200 "$body" "$key" 'Idempotency-Key: fixture-http'
  request POST /api/v2/events/ 401 "$body" 'Authorization: Bearer whrk_invalid'
  request GET /api/v2/stats/ 200 '' "$key"
  path='/ingest/v2/44000000-0000-4000-8000-000000000001/'
  request POST "$path" 401 "$RAW_INBOUND" "X-Webhook-Timestamp: $STAMP" 'X-Webhook-Signature: sha256=invalid'
  request POST "$path" 200 "$RAW_INBOUND" "X-Webhook-Timestamp: $STAMP" "X-Webhook-Signature: sha256=$SIGNATURE"
  request POST "$path" 200 "$RAW_INBOUND" "X-Webhook-Timestamp: $STAMP" "X-Webhook-Signature: sha256=$SIGNATURE"
  request POST /api/v2/events/ 429 "$body" "$key" 'Idempotency-Key: fixture-quota-exhausted'
  standard='/ingest/v2/44000000-0000-4000-8000-000000000002/'
  other='/ingest/v2/44000000-0000-4000-8000-000000000003/'
  request POST "$standard" 401 "$RAW_STANDARD" 'Webhook-Id: fixture-standard-1' "Webhook-Timestamp: $STAMP" 'Webhook-Signature: v1,invalid'
  request POST "$other" 401 "$RAW_STANDARD" 'Webhook-Id: fixture-standard-1' "Webhook-Timestamp: $STAMP" "Webhook-Signature: v1,$STD_ONE"
  request POST "$standard" 401 "$RAW_STANDARD" 'Webhook-Id: fixture-standard-1' 'Webhook-Id: fixture-standard-other' "Webhook-Timestamp: $STAMP" "Webhook-Signature: v1,$STD_ONE"
  request POST "$standard" 200 "$RAW_STANDARD" 'Webhook-Id: fixture-standard-1' "Webhook-Timestamp: $STAMP" "Webhook-Signature: v1,$STD_ONE"
  request POST "$standard" 200 "$RAW_STANDARD" 'Webhook-Id: fixture-standard-1' "Webhook-Timestamp: $STAMP" "Webhook-Signature: v1,$STD_ONE"
  request POST "$standard" 409 "$RAW_STANDARD_CONFLICT" 'Webhook-Id: fixture-standard-1' "Webhook-Timestamp: $STAMP" "Webhook-Signature: v1,$STD_CONFLICT"
  request POST "$standard" 200 "$RAW_STANDARD" 'Webhook-Id: fixture-standard-2' "Webhook-Timestamp: $STAMP" "Webhook-Signature: v1,$STD_TWO"
API_HTTP
[[ "$(docker exec "$db" psql -X -U postgres -d fixture -Atc 'SELECT min(consumed)=2 AND max(consumed)=2 AND count(*)=2 FROM hookstride_data.workspace_intake_grants')" == t ]]
[[ "$(docker exec "$db" psql -X -U postgres -d fixture -Atc 'SELECT count(*) FROM hookstride_data.events')" == 4 ]]
[[ "$(docker exec "$db" psql -X -U postgres -d fixture -Atc 'SELECT count(*) FROM hookstride_data.delivery_outbox')" == 4 ]]
[[ "$(docker exec "$db" psql -X -U postgres -d fixture -Atc 'SELECT count(*) FROM hookstride_data.acceptance_receipts')" == 1 ]]
[[ "$(docker exec "$db" psql -X -U postgres -d fixture -Atc 'SELECT count(*) FROM hookstride_data.inbound_receipts')" == 3 ]]
[[ "$(docker exec "$db" psql -X -U postgres -d fixture -Atc "SELECT array_agg(external_id ORDER BY external_id)::text FROM hookstride_data.inbound_receipts WHERE source_id='44000000-0000-4000-8000-000000000002' AND project_id='11000000-0000-4000-8000-000000000002'")" == '{fixture-standard-1,fixture-standard-2}' ]]
echo "PASS: restricted TLS Standard Webhooks signed identity, replay conflict and cross-project denial"
echo "PASS: restricted HTTP single and signed inbound, duplicate receipts, authentication and quota"

docker exec "$db" psql -X -U postgres -d fixture -v ON_ERROR_STOP=1 \
  -c 'GRANT SELECT ON hookstride_data.events TO hookstride_prod_go_api'
if docker exec "$api" /hookstride-data-plane check-health; then exit 1; fi
docker exec "$db" psql -X -U postgres -d fixture -v ON_ERROR_STOP=1 \
  -c 'REVOKE SELECT ON hookstride_data.events FROM hookstride_prod_go_api'
docker exec "$api" /hookstride-data-plane check-health
docker kill --signal TERM "$api" >/dev/null
[[ "$(timeout 30s docker wait "$api")" == 0 ]]
docker rm "$api" >/dev/null
unset api api_password api_dsn
echo "PASS: restricted TLS API becomes ready, rejects broadened privileges, and drains"
if [[ "$mode" == rehearse ]]; then
  echo "Go image schema, API and worker binding, and egress configuration checks passed; publishing disabled."
  exit 0
fi
printf '%s' "$token" | docker login ghcr.io --username "$GITHUB_ACTOR" --password-stdin
unset token
docker push "$go_image" > "$work/go.log"
docker push "$egress_image" > "$work/egress.log"
python3 scripts/ci/production_candidate.py "$work/go.log" "$RUNNER_TEMP/hookstride-production-go-images.json" --go-egress-push-output "$work/egress.log"
echo "Published tested Go image digests; no production runtime was changed."

