#!/usr/bin/env bash
# Host-only bootstrap; creates operator tools, never copies or switches a DB.
set +x
set -euo pipefail
umask 077
[[ "$(id -u)" == 0 ]] || { echo 'Use the private server/host root terminal.' >&2; exit 1; }
project=${1:?Usage: bash bootstrap_operator.sh COMPOSE_PROJECT}
[[ "$project" =~ ^[a-zA-Z0-9][a-zA-Z0-9_-]*$ ]] || exit 2
apis=$(docker ps -q --filter "label=com.docker.compose.project=$project" --filter 'label=com.docker.compose.service=api')
mapfile -t selected <<< "$apis"
[[ "${#selected[@]}" == 1 && -n "${selected[0]}" ]] || { echo 'Expected one running API for the selected project.' >&2; exit 1; }
api=${selected[0]}
docker exec "$api" test -f /app/scripts/ops/database_archive.py
root=/root/hookstride-database-ops
install -d -m 700 "$root" "$root/scripts" /root/.config/hookstride
docker cp "$api:/app/scripts/ops" "$root/scripts/"
for file in Dockerfile configure_private_env.sh hookstride-backup.service hookstride-backup.timer; do
    docker cp "$api:/app/deploy/database/$file" "$root/$file"
done
image=$(docker inspect --format '{{.Image}}' "$api")
docker image tag "$image" hookstride-database-ops-base:verified
docker build --build-arg APP_IMAGE=hookstride-database-ops-base:verified -t hookstride-database-ops:verified -f "$root/Dockerfile" "$root"
install -d -m 700 -o 10001 -g 10001 /var/lib/hookstride-backups /root/.config/hookstride/recovery
identity=/root/.config/hookstride/recovery/backup.agekey
if [[ ! -e "$identity" ]]; then
    docker run --rm --cap-drop=ALL --security-opt=no-new-privileges \
      --mount type=bind,src=/root/.config/hookstride/recovery,dst=/run/keys \
      hookstride-database-ops:verified age-keygen --output /run/keys/backup.agekey
fi
echo 'Keep the private age identity off-host before cutover; never paste it in chat.'
echo 'Public age recipient:'
docker run --rm --cap-drop=ALL --security-opt=no-new-privileges \
  --mount type=bind,src=/root/.config/hookstride/recovery,dst=/run/keys,readonly \
  hookstride-database-ops:verified age-keygen -y /run/keys/backup.agekey
echo 'No database was copied or switched; no backup schedule was installed.'
echo 'Next: bash /root/hookstride-database-ops/configure_private_env.sh migration'
