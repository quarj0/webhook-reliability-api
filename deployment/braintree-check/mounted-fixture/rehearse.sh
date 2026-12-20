#!/usr/bin/env bash
set -euo pipefail
[[ "$RUNNER_ENVIRONMENT" == github-hosted ]]
[[ "$GITHUB_REPOSITORY" == quarj0/webhook-reliability-api ]]
[[ "$GITHUB_REF_NAME" == feature/braintree-mounted-private-rehearsal ]]
[[ "$(git rev-parse HEAD)" == "$GITHUB_SHA" && "$(uname -m)" == x86_64 ]]
[[ "$GITHUB_RUN_ID" =~ ^[0-9]+$ && "$GITHUB_RUN_ATTEMPT" =~ ^[0-9]+$ ]]
root="$(pwd -P)"
project="hs-bt-fixture-$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT"
capture="$project-check"
dir="$(mktemp -d "$RUNNER_TEMP/hs-bt-mounted.XXXXXX")"
env_file="$dir/fixture.env"
cap_file="$dir/capture.env"
override="$dir/override.yml"
go_image="$project-go:local"
sync_image="$project-sync:local"
sdk_image="$project-sdk:local"
image_tags=("$go_image" "$sync_image" "$sdk_image")
stack=(docker compose --env-file "$env_file" -p "$project"
  -f "$root/docker-compose.go-staging.yml"
  -f "$root/docker-compose.go-staging.braintree-sandbox.yml"
  -f "$root/deployment/braintree-check/go-isolation-guard.compose.yml"
  -f "$override")
launcher=(docker compose --env-file "$cap_file" -p "$capture"
  -f "$root/deployment/braintree-check/compose.yml" --profile sandbox-check)
teardown() {
  rc=$?
  trap - EXIT
  # Scope every operation to this hosted run's projects and dedicated directory.
  if [[ -s "$cap_file" ]]; then "${launcher[@]}" down --remove-orphans >/dev/null 2>&1 || rc=1; fi
  if [[ -s "$env_file" && -s "$override" ]]; then
    "${stack[@]}" down --volumes --remove-orphans >/dev/null 2>&1 || rc=1
  fi
  for prefix in "$project" "$capture"; do
    if [[ -n "$(docker ps -aq --filter "label=com.docker.compose.project=$prefix")" ||
          -n "$(docker network ls -q --filter "label=com.docker.compose.project=$prefix")" ||
          -n "$(docker volume ls -q --filter "label=com.docker.compose.project=$prefix")" ]]; then
      rc=1
    fi
  done
  for image in "${image_tags[@]}"; do
    if docker image inspect "$image" >/dev/null 2>&1; then docker image rm "$image" >/dev/null || rc=1; fi
  done
  sudo rm -rf -- "$dir"
  exit "$rc"
}
trap teardown EXIT
umask 077

pin() {
  docker pull --platform linux/amd64 "$1" >&2
  local digest
  digest="$(docker image inspect "$1" --format '{{index .RepoDigests 0}}')"
  [[ "$digest" =~ @sha256:[0-9a-f]{64}$ ]]
  printf '%s@%s' "$1" "${digest##*@}"
}
go_base="$(pin golang:1.27.4-alpine)"
py_base="$(pin python:3.14.6-slim)"
uv_base="$(pin ghcr.io/astral-sh/uv:0.12.4)"
pg_image="$(pin postgres:17-alpine)"
[[ "$go_base" == golang:1.27.4-alpine@* && "$py_base" == python:3.14.6-slim@* &&
   "$uv_base" == ghcr.io/astral-sh/uv:0.12.4@* && "$pg_image" == postgres:17-alpine@* ]]
build_pinned() {
  local source="$1" image="$2" context="$3"
  python3 - "$source" "$go_base" "$py_base" "$uv_base" > "$dir/generated.Dockerfile" <<'PY'
import sys
from pathlib import Path

source, go, py, uv = sys.argv[1:]
text = Path(source).read_text()
replacements = {
    "FROM golang:1.27.4-alpine ": f"FROM {go} ",
    "FROM python:3.14.6-slim": f"FROM {py}",
    "COPY --from=ghcr.io/astral-sh/uv:0.12.4 ": f"COPY --from={uv} ",
}
for old, new in replacements.items():
    text = text.replace(old, new)
for line in text.splitlines():
    if line.startswith("FROM "):
        assert line.split()[1] in (go, py, "scratch"), line
    if line.startswith("COPY --from="):
        assert line.split()[1] in (f"--from={uv}", "--from=dependencies", "--from=build"), line
print(text, end="")
PY
  docker build --platform linux/amd64 --provenance=false --pull=false -f "$dir/generated.Dockerfile" \
    --label "org.opencontainers.image.revision=$GITHUB_SHA" -t "$image" "$context"
}
build_pinned "$root/dataplane/Dockerfile" "$go_image" "$root/dataplane"
build_pinned "$root/deploy/go-staging/Dockerfile.sync" "$sync_image" "$root"
build_pinned "$root/deploy/go-staging/Dockerfile.braintree-sandbox" "$sdk_image" "$root"
for image in "$go_image" "$sync_image" "$sdk_image"; do
  docker image inspect "$image" --format '{{.Id}} {{.Architecture}} {{index .Config.Labels "org.opencontainers.image.revision"}}' |
    grep -E "^sha256:[0-9a-f]{64} amd64 $GITHUB_SHA$"
done

# The exact guard removes shared networks; tighten unused fixture bridges too.
cat > "$override" <<EOF
services:
  postgres:
    image: "$pg_image"
    restart: "no"
  django-fixture:
    image: "$pg_image"
    restart: "no"
    networks: [control-db]
    environment:
      POSTGRES_USER: fixture
      POSTGRES_DB: hookstride_braintree_fixture
      POSTGRES_PASSWORD: disposable-fixture-only
    healthcheck:
      test: ["CMD", "pg_isready", "-h", "127.0.0.1", "-U", "fixture", "-d", "hookstride_braintree_fixture"]
      interval: 2s
      timeout: 2s
      retries: 30
  init-schema:
    image: "$go_image"
  go-api:
    image: "$go_image"
    restart: "no"
  go-destination-probe:
    image: "$go_image"
  go-worker:
    image: "$go_image"
  braintree-sandbox-verifier:
    image: "$sdk_image"
  config-sync:
    image: "$sync_image"
    networks: !override [control-db]
    environment:
      HOOKSTRIDE_BRAINTREE_MOUNTED_FIXTURE: github-disposable
    volumes:
      - "$root/dataplane:/fixture-sql:ro"
      - "$dir/server.crt:/app/fixture-ca.crt:ro"
      - "$root/deployment/braintree-check/mounted-fixture/bootstrap.py:/app/fixture.py:ro"
networks:
  api-access:
    internal: true
  source-uplink:
    internal: true
  proxy-uplink:
    internal: true
EOF
for socket_dir in sdk relay capture; do
  sudo install -d -m 0770 -o 65532 -g 65532 "$dir/$socket_dir"
done
printf '%s\n' fixturemerchant > "$dir/merchant"
printf '%s\n' fixturepublic > "$dir/public"
printf '%s\n' fixtureprivate > "$dir/private"
openssl rand -hex 32 > "$dir/verifier-token"
openssl rand -hex 32 > "$dir/relay-token"
sudo chown 65532:65532 "$dir"/{merchant,public,private,verifier-token,relay-token}
signing_key="$(openssl rand -base64 32)"
delivery_key="$(openssl rand -base64 32)"
inbound_key="$(openssl rand -base64 32)"
openssl req -x509 -newkey rsa:3072 -sha256 -nodes -days 1 \
  -subj /CN=django-fixture -addext subjectAltName=DNS:django-fixture \
  -keyout "$dir/server.key" -out "$dir/server.crt"
chmod 0644 "$dir/server.crt"
django_key="$(openssl rand -hex 36)"
cat > "$env_file" <<EOF
HOOKSTRIDE_GO_STAGING_POSTGRES_PASSWORD=disposable-fixture-only
HOOKSTRIDE_GO_STAGING_DJANGO_SECRET_KEY=$django_key
HOOKSTRIDE_GO_STAGING_SOURCE_DATABASE_URL=postgresql://fixture:disposable-fixture-only@django-fixture:5432/hookstride_braintree_fixture?sslmode=verify-full&sslrootcert=/app/fixture-ca.crt&gssencmode=disable
HOOKSTRIDE_GO_STAGING_SOURCE_SIGNING_KEYS={"k1":"$signing_key"}
HOOKSTRIDE_GO_DELIVERY_CONFIG_KEY=$delivery_key
HOOKSTRIDE_GO_INBOUND_CONFIG_KEY=$inbound_key
HOOKSTRIDE_BRAINTREE_VERIFIER_SOCKET_DIR=$dir/sdk
HOOKSTRIDE_BRAINTREE_RELAY_SOCKET_DIR=$dir/relay
HOOKSTRIDE_BRAINTREE_PRIVATE_TOKEN_FILE=$dir/verifier-token
HOOKSTRIDE_BRAINTREE_RELAY_TOKEN_FILE=$dir/relay-token
BRAINTREE_SANDBOX_MERCHANT_ID_FILE=$dir/merchant
BRAINTREE_SANDBOX_PUBLIC_KEY_FILE=$dir/public
BRAINTREE_SANDBOX_PRIVATE_KEY_FILE=$dir/private
EOF
for kind in TARGET WORKSPACE PROJECT SOURCE ACTIVATION DESTINATION; do
  printf 'HOOKSTRIDE_BRAINTREE_%s_ID=00000000-0000-0000-0000-000000000001\n' "$kind" >> "$env_file"
done
python3 deployment/braintree-check/assert_isolated_compose.py
"${stack[@]}" config --format json | python3 -c '
import json,sys
y=json.load(sys.stdin)
assert all(n.get("internal") and not n.get("external") for n in y["networks"].values())
assert all(not n.get("external") for n in y["volumes"].values())
assert all(not n.get("ports") for n in y["services"].values())
assert set(y["services"]["go-api"]["networks"])=={"control-db"}
assert y["services"]["braintree-sandbox-verifier"]["network_mode"]=="none"
'
"${stack[@]}" up -d --no-build --pull never --wait --wait-timeout 60 postgres django-fixture
django_db_id="$("${stack[@]}" ps -q django-fixture)"
[[ "$django_db_id" =~ ^[a-f0-9]{64}$ ]]
docker cp "$dir/server.key" "$django_db_id:/tmp/bt-django.key"
docker cp "$dir/server.crt" "$django_db_id:/tmp/bt-django.crt"
docker exec "$django_db_id" chown postgres:postgres /tmp/bt-django.key /tmp/bt-django.crt
docker exec "$django_db_id" chmod 600 /tmp/bt-django.key
docker exec -i "$django_db_id" psql -X -v ON_ERROR_STOP=1 -U fixture -d hookstride_braintree_fixture <<'SQL'
ALTER SYSTEM SET ssl_cert_file = '/tmp/bt-django.crt';
ALTER SYSTEM SET ssl_key_file = '/tmp/bt-django.key';
ALTER SYSTEM SET ssl=on;
SELECT pg_reload_conf();
SQL
for _ in {1..30}; do
  if [[ "$(docker exec "$django_db_id" psql -XAt -U fixture -d hookstride_braintree_fixture -c 'SHOW ssl')" == on ]]; then break; fi
  sleep 1
done
[[ "$(docker exec "$django_db_id" psql -XAt -U fixture -d hookstride_braintree_fixture -c 'SHOW ssl')" == on ]]
# Database init is completed by the real Go command from the guarded baseline.
"${stack[@]}" run --rm --no-deps --pull never init-schema
"${stack[@]}" run --rm --no-deps --pull never -T config-sync python /app/fixture.py seed > "$dir/scope"
[[ "$(wc -l < "$dir/scope")" -eq 6 ]]
for kind in TARGET WORKSPACE PROJECT SOURCE ACTIVATION DESTINATION; do
  [[ "$(grep -Ec "^HOOKSTRIDE_BRAINTREE_${kind}_ID=[a-f0-9-]{36}$" "$dir/scope")" -eq 1 ]]
done
sed -i -E '/^HOOKSTRIDE_BRAINTREE_(TARGET|WORKSPACE|PROJECT|SOURCE|ACTIVATION|DESTINATION)_ID=/d' "$env_file"
cat "$dir/scope" >> "$env_file"
target="$(sed -n 's/^HOOKSTRIDE_BRAINTREE_TARGET_ID=//p' "$dir/scope")"
printf 'HOOKSTRIDE_GO_FLEET_TARGET_ID=%s\n' "$target" >> "$env_file"
"${stack[@]}" run --rm --no-deps --pull never -T config-sync python /app/fixture.py before

"${stack[@]}" up -d --no-deps --no-build --pull never --wait --wait-timeout 70 go-api braintree-sandbox-verifier
check_path="/braintree-sandbox-check/$(openssl rand -hex 16)"
cat > "$cap_file" <<EOF
CHECK_LAUNCHER_IMAGE=$go_image
CHECK_APPROVED_TARGET_ID=$target
CHECK_RUNTIME_TARGET_ID=$target
CHECK_ROUTE_PATH=$check_path
CHECK_CLOSES_AT=$(date -u -d '+75 seconds' '+%Y-%m-%dT%H:%M:%SZ')
CHECK_CAPTURE_SOCKET_DIR=$dir/capture
CHECK_RELAY_SOCKET_DIR=$dir/relay
CHECK_RELAY_TOKEN_FILE=$dir/relay-token
EOF
"${launcher[@]}" up -d --no-build --pull never capture

api_id="$("${stack[@]}" ps -q go-api)"
sdk_id="$("${stack[@]}" ps -q braintree-sandbox-verifier)"
cap_id="$("${launcher[@]}" ps -q capture)"
for id in "$api_id" "$sdk_id" "$cap_id"; do [[ "$id" =~ ^[a-f0-9]{64}$ ]]; done
for pair in "$api_id $go_image" "$sdk_id $sdk_image" "$cap_id $go_image"; do
  read -r id image <<<"$pair"
  [[ "$(docker inspect "$id" --format '{{.Image}}')" == "$(docker image inspect "$image" --format '{{.Id}}')" ]]
done
for id in "$sdk_id" "$cap_id"; do
  [[ "$(docker inspect "$id" --format '{{.HostConfig.NetworkMode}}')" == none ]]
done
[[ "$(docker inspect "$api_id" --format '{{len .NetworkSettings.Networks}}')" == 1 ]]
[[ "$(docker inspect "$api_id" --format '{{len .HostConfig.PortBindings}}')" == 0 ]]
[[ -z "$("${stack[@]}" ps -q go-worker go-destination-probe egress-proxy)" ]]
for sock in "$dir/sdk/sdk.sock" "$dir/relay/relay.sock" "$dir/capture/check.sock"; do
  for _ in {1..30}; do sudo test -S "$sock" && break; sleep 1; done
  sudo test -S "$sock"
done

# The only callback enters the private capture socket. Form stays in the pipe.
docker run --rm --network none --read-only --cap-drop ALL --security-opt no-new-privileges \
  -v "$root/dataplane/testdata/braintree_offline_sdk_fixture.py:/app/fixture-sign.py:ro" \
  "$sdk_image" /app/.venv/bin/python /app/fixture-sign.py generate check |
  sudo curl --silent --show-error --fail --noproxy '*' --max-time 20 --unix-socket "$dir/capture/check.sock" \
    -o /dev/null -H 'Content-Type: application/x-www-form-urlencoded' \
    --data-binary @- "http://localhost$check_path"
"${stack[@]}" run --rm --no-deps --pull never -T config-sync python /app/fixture.py after

for _ in {1..85}; do
  if [[ "$(docker inspect "$cap_id" --format '{{.State.Running}}')" == false ]]; then break; fi
  sleep 1
done
[[ "$(docker inspect "$cap_id" --format '{{.State.Status}} {{.State.ExitCode}}')" == 'exited 0' ]]
! sudo test -e "$dir/capture/check.sock"
echo 'Private mounted Compose rehearsal passed: 3 Unix sockets, one receipt/debit/queue, zero outbound attempts, capture expiry.'

# Export only after the mounted smoke passes and closes its capture listener.
# Never archive generated controls, database volumes, payloads, or credentials.
postgres_tag="$project-postgres:local"
docker tag "$pg_image" "$postgres_tag"
image_tags+=("$postgres_tag")
artifact_dir="$RUNNER_TEMP/braintree-mounted-artifact"
package="$dir/package"
mkdir "$artifact_dir" "$package"
host_project="$project-host-render"
cat > "$dir/host-render.env" <<EOF
FIXTURE_POSTGRES_IMAGE=$postgres_tag
FIXTURE_GO_IMAGE=$go_image
FIXTURE_SYNC_IMAGE=$sync_image
FIXTURE_SDK_IMAGE=$sdk_image
FIXTURE_CONTROL_SUBNET=172.30.253.0/29
FIXTURE_SOURCE_DIR=$root
FIXTURE_DJANGO_CA_FILE=$dir/server.crt
FIXTURE_DJANGO_KEY=$django_key
FIXTURE_INBOUND_CONFIG_KEY=$inbound_key
FIXTURE_DELIVERY_CONFIG_KEY=$delivery_key
FIXTURE_SIGNING_KEYS={"k1":"$signing_key"}
FIXTURE_VERIFIER_DIR=$dir/sdk
FIXTURE_RELAY_DIR=$dir/relay
FIXTURE_VERIFIER_TOKEN_FILE=$dir/verifier-token
FIXTURE_RELAY_TOKEN_FILE=$dir/relay-token
FIXTURE_MERCHANT_FILE=$dir/merchant
FIXTURE_PUBLIC_KEY_FILE=$dir/public
FIXTURE_PRIVATE_KEY_FILE=$dir/private
EOF
cat "$dir/scope" >> "$dir/host-render.env"
docker compose --env-file "$dir/host-render.env" -p "$host_project" \
  -f deployment/braintree-check/mounted-fixture/host-only.compose.yml config --format json |
  python3 deployment/braintree-check/mounted-fixture/validate_host_render.py "$host_project" \
    172.30.253.0/29 "$postgres_tag" "$go_image" "$sdk_image" "$sync_image"

# Produce a separate Docker archive for each expected tag, with OCI mapping.
for pair in "go $go_image" "sync $sync_image" "sdk $sdk_image" "postgres $postgres_tag"; do
  read -r role tag <<<"$pair"
  docker image save "$tag" > "$package/image-$role.tar"
  runtime_id="$(docker image inspect "$tag" --format '{{.Id}}')"
  python3 deployment/braintree-check/mounted-fixture/archive_identity.py \
    "$package/image-$role.tar" "$tag" "$runtime_id" > "$package/image-$role.json"
done
git archive --format=tar "$GITHUB_SHA" \
  docker-compose.go-staging.yml docker-compose.go-staging.braintree-sandbox.yml \
  deployment/braintree-check/compose.yml deployment/braintree-check/go-isolation-guard.compose.yml \
  deployment/braintree-check/prepare_shared_daemon.py deployment/braintree-check/assert_isolated_compose.py \
  deployment/braintree-check/mounted-fixture \
  dataplane/paid_pending_publisher_draft.sql dataplane/delivery_claim_authority_draft.sql \
  dataplane/delivery_retention_authority.sql dataplane/testdata/braintree_offline_sdk_fixture.py \
  > "$package/source.tar"
printf 'source=%s\nworkflow_run=%s\nworkflow_attempt=%s\nplatform=linux/amd64\ngo_base=%s\npython_base=%s\nuv_base=%s\npostgres_base=%s\n' \
  "$GITHUB_SHA" "$GITHUB_RUN_ID" "$GITHUB_RUN_ATTEMPT" "$go_base" "$py_base" "$uv_base" "$pg_image" \
  > "$package/provenance.txt"
(
  cd "$package"
  sha256sum image-*.tar image-*.json source.tar provenance.txt > SHA256SUMS
  sha256sum -c SHA256SUMS
  tar -cf - SHA256SUMS image-*.tar image-*.json source.tar provenance.txt |
    gzip -n -4 > "$artifact_dir/braintree-mounted-private.tar.gz"
)
(
  cd "$artifact_dir"
  sha256sum braintree-mounted-private.tar.gz > archive.sha256
  cat archive.sha256
)
