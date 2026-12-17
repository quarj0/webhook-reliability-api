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
docker network create --internal "$network" >/dev/null
probe="$(docker run -d --network "$network" --network-alias fixture-serving-probe \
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
docker run --rm --network "$network" -e HOOKSTRIDE_DATA_PLANE_DATABASE_URL="postgresql://postgres:$password@fixture-db:5432/fixture?sslmode=disable" "$go_image" init-schema
[[ "$(docker exec "$db" psql -X -U postgres -d fixture -Atc "SELECT to_regclass('hookstride_data.events') IS NOT NULL")" == t ]]
if [[ "$mode" == rehearse ]]; then
  echo "Go image schema initialization and egress configuration checks passed; publishing disabled."
  exit 0
fi
printf '%s' "$token" | docker login ghcr.io --username "$GITHUB_ACTOR" --password-stdin
unset token
docker push "$go_image" > "$work/go.log"
docker push "$egress_image" > "$work/egress.log"
python3 scripts/ci/production_candidate.py "$work/go.log" "$RUNNER_TEMP/hookstride-production-go-images.json" --go-egress-push-output "$work/egress.log"
echo "Published tested Go image digests; no production runtime was changed."

