#!/usr/bin/env bash
set -Eeuo pipefail
base="$1"
[[ "$DOCKER_HOST" == unix:///tmp/hsd.*/run/docker.sock && "$(id -un)" == gha-hookstride-ci ]]
docker build -q -t hookstride-rehearsal:blue baseline
docker build -q -t hookstride-rehearsal:green candidate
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
