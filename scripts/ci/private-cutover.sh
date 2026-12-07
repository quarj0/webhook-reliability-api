#!/usr/bin/env bash
set -Eeuo pipefail
base="$1"
[[ "$DOCKER_HOST" == unix:///tmp/hsd.*/run/docker.sock && "$(id -un)" == gha-hookstride-ci ]]
docker build -q -t hookstride-rehearsal:blue baseline
candidate_revision=6258ed25ec00a5c470e02b0c1ca890d6b9e31239
[[ "$(git -C candidate rev-parse HEAD)" == "$candidate_revision" ]]
[[ -z "$(git -C candidate status --porcelain --untracked-files=all)" ]]
docker build -q --label "org.opencontainers.image.revision=$candidate_revision" \
  -t hookstride-rehearsal:green candidate
docker network create qa-net >/dev/null
secret="$(openssl rand -hex 32)"
password="$(openssl rand -hex 24)"
source_key="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32) + "=")')"
signing_key="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32) + "=")')"
for item in "$secret" "$password" "$source_key" "$signing_key"; do echo "::add-mask::$item"; done
docker run -d --name qa-postgres --network qa-net -e POSTGRES_USER=fixture -e POSTGRES_DB=fixture -e POSTGRES_PASSWORD="$password" postgres:18 >/dev/null
docker run -d --name qa-redis --network qa-net redis:7-alpine >/dev/null
for _ in {1..60}; do
  docker exec qa-postgres pg_isready -U fixture -d fixture >/dev/null && docker exec qa-redis redis-cli ping | grep -qx PONG && break
  sleep 1
done
docker exec qa-postgres pg_isready -U fixture -d fixture >/dev/null
docker exec qa-redis redis-cli ping | grep -qx PONG
cat >"$base/app-env" <<EOF
DJANGO_DEBUG=1
DJANGO_SECRET_KEY=$secret
DJANGO_ALLOWED_HOSTS=blue.rehearsal.test,green.rehearsal.test,cutover.rehearsal.test
HOOKSTRIDE_API_DEV=0
DATABASE_URL=postgresql://fixture:$password@qa-postgres:5432/fixture?sslmode=disable
CACHE_URL=redis://qa-redis:6379/2
CELERY_BROKER_URL=redis://qa-redis:6379/0
CELERY_RESULT_BACKEND=redis://qa-redis:6379/1
WEBHOOK_INGRESS_ENABLED=1
WEBHOOK_INGRESS_ENCRYPTION_KEY=$source_key
WEBHOOK_SIGNING_KEYS={"k1":"$signing_key"}
WEBHOOK_SIGNING_ACTIVE_KEY_ID=k1
EOF
docker run --rm --network qa-net --env-file "$base/app-env" hookstride-rehearsal:blue python manage.py migrate --noinput
docker run -d --name qa-blue --network qa-net --env-file "$base/app-env" hookstride-rehearsal:blue >/dev/null
docker exec -i qa-blue python manage.py shell --no-imports < scripts/ci/private-cutover-fixture.py | tail -n1 >"$base/fixture.json"
token="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["token"])' "$base/fixture.json")"
echo "::add-mask::$token"
mkdir -m 700 "$base/traefik"
docker run -d --name qa-traefik --network qa-net -p 127.0.0.1::8080 -v "$base/traefik:/dynamic:ro" traefik:v3.6 --entrypoints.qa.address=:8080 --providers.file.directory=/dynamic --providers.file.watch=true --providers.providersthrottleduration=0s >/dev/null
address="$(docker port qa-traefik 8080/tcp)"
[[ "$address" =~ ^127\.0\.0\.1:[0-9]+$ ]]
python3 scripts/ci/private-cutover-check.py "$base" "$address"

# Only the dedicated private artifact job may export the exact rehearsed image.
if [[ -n "${HOOKSTRIDE_CANDIDATE_OUTPUT:-}" ]]; then
  [[ "$GITHUB_REF" == refs/heads/qa/production-api-image-6258ed2 ]]
  out="$HOOKSTRIDE_CANDIDATE_OUTPUT"
  [[ "$out" == "$RUNNER_TEMP"/hookstride-private-candidate.* && -d "$out" && ! -L "$out" ]]
  tag="hookstride-production-candidate:$candidate_revision"
  image_id="$(docker image inspect --format '{{.Id}}' hookstride-rehearsal:green)"
  [[ "$image_id" =~ ^sha256:[0-9a-f]{64}$ ]]
  docker tag "$image_id" "$tag"
  docker image save "$tag" | gzip -1n > "$out/candidate.tar.gz"
  archive_size="$(stat -c %s "$out/candidate.tar.gz")"
  # One short-lived artifact only; fail rather than enlarge the storage budget.
  (( archive_size > 0 && archive_size <= 350 * 1024 * 1024 ))
  (
    cd "$out"
    sha256sum candidate.tar.gz > SHA256SUMS
    sha256sum -c SHA256SUMS
  )
  docker rm -f qa-green >/dev/null
  docker image rm hookstride-rehearsal:green "$tag" >/dev/null
  if docker image inspect "$image_id" >/dev/null 2>&1; then
    echo 'Round-trip verification requires a clean candidate image store.' >&2
    exit 1
  fi
  docker image load -i "$out/candidate.tar.gz" >/dev/null
  read -r loaded_id revision os arch appuser < <(
    docker image inspect --format \
      '{{.Id}} {{index .Config.Labels "org.opencontainers.image.revision"}} {{.Os}} {{.Architecture}} {{.Config.User}}' \
      "$tag"
  )
  [[ "$loaded_id" == "$image_id" && "$revision" == "$candidate_revision" ]]
  [[ "$os/$arch" == linux/amd64 && "$appuser" == appuser ]]
  docker run --rm --network none "$loaded_id" python -c 'import django, gunicorn'
  printf '%s\n' "$candidate_revision" > "$out/REVISION"
  printf '%s\n' "$loaded_id" > "$out/IMAGE_ID"
  {
    echo '### Private Hookstride API candidate'
    echo
    printf -- '- Source commit: `%s`\n' "$candidate_revision"
    printf -- '- Immutable local Docker image ID: `%s`\n' "$loaded_id"
    printf -- '- Archive SHA-256: `%s`\n' "$(cut -d ' ' -f 1 < "$out/SHA256SUMS")"
    printf -- '- Archive size: %s bytes\n' "$archive_size"
    echo '- Exact image passed private cutover, archive verification, clean reload and offline runtime import.'
    echo '- No registry push, production image load, deployment, migration or routing occurred.'
  } >> "$GITHUB_STEP_SUMMARY"
  printf 'Private candidate verified: %s %s\n' "$candidate_revision" "$loaded_id"
  printf 'Candidate archive SHA-256: %s\n' "$(cut -d ' ' -f 1 < "$out/SHA256SUMS")"
fi
