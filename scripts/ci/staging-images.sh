#!/usr/bin/env bash
# Called only by the disposable, verified rootless builder after dev runtime checks.
set -Eeuo pipefail
[[ "$GITHUB_REPOSITORY" == quarj0/webhook-reliability-api && "$GITHUB_EVENT_NAME" == push ]]
case "$GITHUB_REF" in
  refs/heads/backend-dev|refs/heads/release/backend-dashboard-parity|refs/heads/release/backend-dev-reconciliation) ;;
  *) echo "Refusing staging image rehearsal from an unexpected branch." >&2; exit 1 ;;
esac
[[ "$(git rev-parse HEAD)" == "$GITHUB_SHA" ]]
[[ "${RUNNER_ENVIRONMENT:-}" == github-hosted ]]
[[ "$DOCKER_HOST" == unix:///var/run/docker.sock && "$DOCKER_CONFIG" == "$RUNNER_TEMP"/hsd.????????/config ]]
docker -H "$DOCKER_HOST" info >/dev/null

prefix=ghcr.io/quarj0/hookstride-staging
tag="$GITHUB_SHA-$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT"
labels=(--label "org.opencontainers.image.source=https://github.com/$GITHUB_REPOSITORY" --label "org.opencontainers.image.revision=$GITHUB_SHA")
roles=(django django-egress go go-sync go-egress)
ref() { printf "%s-%s:%s" "$prefix" "$1" "$tag"; }
# Reuse the actual Django image exercised by the existing rootless tests.
docker tag hookstride-api-dev:ci "$(ref django)"
docker build "${labels[@]}" -f deploy/egress/Dockerfile.staging -t "$(ref django-egress)" .
docker build "${labels[@]}" -t "$(ref go)" ./dataplane
docker build "${labels[@]}" -f deploy/go-staging/Dockerfile.sync -t "$(ref go-sync)" .
docker build "${labels[@]}" -f deploy/egress/Dockerfile.go-staging -t "$(ref go-egress)" .
# Smoke-check the exact candidate images before any registry upload.
for role in django-egress go-egress; do
  docker run --rm --network none --entrypoint squid "$(ref "$role")" -k parse
done
docker run --rm --network none --entrypoint sh "$(ref go-sync)" -c 'python -c "import django" && sh -n deploy/go-staging/refresh-project.sh && timeout --kill-after=2s 1s true && test -r /proc/uptime'
go_exit=0
go_output="$(docker run --rm --network none "$(ref go)" serve 2>&1)" || go_exit=$?
[[ "$go_exit" == 1 && "$go_output" == *"HOOKSTRIDE_DATA_PLANE_DATABASE_URL is required"* ]]
for role in "${roles[@]}"; do
  [[ "$(docker image inspect --format '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$(ref "$role")")" == "$GITHUB_SHA" ]]
done
# Test branch builds never authenticate to GHCR. Publishing is opt-in.
if [[ "$GITHUB_REF" != refs/heads/backend-dev || "${HOOKSTRIDE_STAGE_GHCR_ENABLED:-false}" != true ]]; then
  echo "Staging candidate images built and smoke-checked; registry upload disabled."
  exit 0
fi
: "${GHCR_TOKEN:?GHCR token required}"
printf "%s" "$GHCR_TOKEN" | docker login ghcr.io --username "$GITHUB_ACTOR" --password-stdin
unset GHCR_TOKEN
manifest="$RUNNER_TEMP/hookstride-staging-images.json"
rm -f "$manifest"
entries="$(mktemp "$DOCKER_CONFIG/images.XXXXXXXX")"
# A transient registry blob error can happen after some layers uploaded.
# Retry the same tested image and tag only; never emit a partial receipt.
push_candidate_image() {
  local image="$1" output="$2" attempt status
  for attempt in 1 2 3; do
    if docker push "$image" >"$output" 2>&1; then
      cat "$output"
      return 0
    else
      status=$?
    fi
    cat "$output" >&2
    if (( attempt == 3 )) || ! grep -Fxq 'unknown blob' "$output"; then
      return "$status"
    fi
    printf 'Registry returned unknown blob for %s (attempt %s/3); retrying.\n' "$image" "$attempt" >&2
    sleep "$((attempt * 2))"
  done
}
push_output="$(mktemp "$DOCKER_CONFIG/push.XXXXXXXX")"
for role in "${roles[@]}"; do
  image="$(ref "$role")"
  push_candidate_image "$image" "$push_output"
  repository="$prefix-$role"
  digest="$(docker image inspect --format '{{range .RepoDigests}}{{println .}}{{end}}' "$image" | grep -E "^$repository@sha256:[a-f0-9]{64}$")"
  [[ "$(wc -l <<< "$digest")" == 1 ]]
  printf "%s\t%s\n" "$role" "$digest" >> "$entries"
done
docker logout ghcr.io
python3 - "$entries" "$manifest" <<'PY'
import json, os, pathlib, sys
entries = dict(line.split("\t", 1) for line in pathlib.Path(sys.argv[1]).read_text().splitlines())
assert set(entries) == {"django", "django-egress", "go", "go-sync", "go-egress"}
pathlib.Path(sys.argv[2]).write_text(json.dumps({"commit": os.environ["GITHUB_SHA"], "run_id": os.environ["GITHUB_RUN_ID"], "run_attempt": os.environ["GITHUB_RUN_ATTEMPT"], "images": entries}, indent=2) + "\n")
PY
echo "Published staging candidate image digests. Deployment still requires the complete CI gate."
