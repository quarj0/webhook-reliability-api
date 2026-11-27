#!/bin/sh
# Coolify deployment helper: requires only sh and Docker, never worker socket access.
set -eu
project=${1:?Usage: sh enforce_worker_isolation.sh COMPOSE_PROJECT [--repair] [go]}
mode=${2:---inspect}
runtime=${3:-django}
case "$project" in ''|*[!a-zA-Z0-9_-]*) echo 'Invalid Compose project' >&2; exit 2;; esac
case "$mode" in --inspect|--repair) ;; *) echo 'Use --inspect or --repair' >&2; exit 2;; esac
case "$runtime" in
    django) service=worker; marker=HOOKSTRIDE_API_DEV=1;;
    go) service=go-worker; marker=HOOKSTRIDE_GO_REQUIRE_ISOLATED_WORKER=1;;
    *) echo 'Use django or go' >&2; exit 2;;
esac
workers=$(docker ps -aq --filter "label=com.docker.compose.project=$project" --filter "label=com.docker.compose.service=$service")
set -- $workers
[ "$#" -eq 1 ] || { echo 'Expected exactly one staging worker' >&2; exit 1; }
worker=$1
[ "$(docker inspect --format '{{index .Config.Labels "com.docker.compose.project"}}' "$worker")" = "$project" ]
[ "$(docker inspect --format '{{index .Config.Labels "com.docker.compose.service"}}' "$worker")" = "$service" ]
dev=$(docker inspect --format "{{range .Config.Env}}{{if eq . \"$marker\"}}staging{{end}}{{end}}" "$worker")
[ "$dev" = staging ] || { echo 'Refusing to modify a non-staging worker' >&2; exit 1; }
networks=$(docker inspect --format '{{range $name,$net := .NetworkSettings.Networks}}{{$name}}{{println}}{{end}}' "$worker")
internal=0
external=''
has_db=0
has_egress=0
for network in $networks; do
    state=$(docker network inspect --format '{{.Internal}}' "$network")
    case "$state" in
        true)
            internal=$((internal + 1))
            case "$network" in
                "${project}_worker-db") has_db=1;;
                "${project}_delivery-egress") has_egress=1;;
            esac
            ;;
        false) external="$external $network";;
        *) echo 'Unknown network state' >&2; exit 1;;
    esac
done
[ "$internal" -ge 2 ] || { echo 'Expected private broker and egress networks' >&2; exit 1; }
if [ "$runtime" = go ] && [ "$has_db:$has_egress:$internal" != 1:1:2 ]; then
    echo 'Expected exactly the private Go worker database and egress bridges' >&2
    exit 1
fi
printf 'Staging worker %s; external networks:%s\n' "$worker" "${external:- none}"
if [ "$mode" = --inspect ]; then
    [ -z "$external" ]
    exit
fi
if [ -n "$external" ]; then
    # Stop the restart loop first. Docker tears down endpoints on exit; trying
    # to disconnect during an automatic restart races with endpoint creation.
    docker stop "$worker" >/dev/null
fi
for network in $external; do
    docker network disconnect --force "$network" "$worker"
done
if [ -n "$external" ]; then
    docker start "$worker" >/dev/null
fi
# Inspect the actual resulting topology again before the network smoke check.
networks=$(docker inspect --format '{{range $name,$net := .NetworkSettings.Networks}}{{$name}}{{println}}{{end}}' "$worker")
for network in $networks; do
    [ "$(docker network inspect --format '{{.Internal}}' "$network")" = true ] || exit 1
done
case "$runtime" in
    django) docker exec "$worker" python deploy/egress/smoke_check.py;;
    go) docker exec "$worker" /hookstride-data-plane check-worker-network;;
esac
