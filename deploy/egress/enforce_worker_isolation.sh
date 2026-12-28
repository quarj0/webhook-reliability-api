#!/bin/sh
# Coolify deployment helper: requires only sh and Docker, never worker socket access.
set -eu
project=${1:?Usage: sh enforce_worker_isolation.sh COMPOSE_PROJECT [--repair] [--staging|--production|go]}
mode=${2:---inspect}
profile=${3:---staging}
case "$project" in ''|*[!a-zA-Z0-9_-]*) echo 'Invalid Compose project' >&2; exit 2;; esac
case "$mode" in --inspect|--repair) ;; *) echo 'Use --inspect or --repair' >&2; exit 2;; esac
case "$profile" in
    --staging|--production) service=worker; marker=HOOKSTRIDE_API_DEV=1;;
    go) service=go-worker; marker=HOOKSTRIDE_GO_REQUIRE_ISOLATED_WORKER=1;;
    *) echo 'Use --staging, --production or go' >&2; exit 2;;
esac
workers=$(docker ps -aq --filter "label=com.docker.compose.project=$project" --filter "label=com.docker.compose.service=$service")
set -- $workers
[ "$#" -eq 1 ] || { echo 'Expected exactly one worker' >&2; exit 1; }
worker=$1
[ "$(docker inspect --format '{{index .Config.Labels "com.docker.compose.project"}}' "$worker")" = "$project" ]
[ "$(docker inspect --format '{{index .Config.Labels "com.docker.compose.service"}}' "$worker")" = "$service" ]
dev=$(docker inspect --format "{{range .Config.Env}}{{if eq . \"$marker\"}}staging{{end}}{{end}}" "$worker")
if [ "$profile" = --production ]; then
    [ "$dev" != staging ] || { echo 'Production profile cannot modify staging' >&2; exit 1; }
    for pair in HOOKSTRIDE_WORKER_ISOLATION=production POSTGRES_CONNECT_HOSTADDR=10.240.242.4 POSTGRES_CONNECT_PORT=5432 WEBHOOK_EGRESS_PROXY=http://10.240.242.3:3128; do
        present=$(docker inspect --format "{{range .Config.Env}}{{if eq . \"$pair\"}}yes{{end}}{{end}}" "$worker")
        [ "$present" = yes ] || { echo 'Private production gateway profile missing' >&2; exit 1; }
    done
else
    [ "$dev" = staging ] || { echo 'Refusing to modify a non-staging worker' >&2; exit 1; }
fi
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
if [ "$profile" = go ] && [ "$has_db:$has_egress:$internal" != 1:1:2 ]; then
    echo 'Expected exactly the private Go worker database and egress bridges' >&2
    exit 1
fi
printf 'Isolated worker %s; external networks:%s\n' "$worker" "${external:- none}"
if [ "$mode" = --inspect ]; then
    [ -z "$external" ]
    if [ "$profile" = go ]; then
        sh "$(dirname "$0")/enforce_go_probe_isolation.sh" "$project" "$mode"
    fi
    exit
fi
if [ "$profile" = --production ]; then
    gateways=$(docker ps -q --filter "label=com.docker.compose.project=$project" --filter 'label=com.docker.compose.service=database-gateway')
    set -- $gateways
    [ "$#" -eq 1 ] || { echo 'Expected exactly one running database gateway' >&2; exit 1; }
    gateway=$1
    [ "$(docker inspect --format '{{.State.Health.Status}}' "$gateway")" = healthy ]
    worker_net=$(docker inspect --format '{{range $net := .NetworkSettings.Networks}}{{if eq .IPAddress "10.240.242.2"}}{{.NetworkID}}{{else}}{{with .IPAMConfig}}{{if eq .IPv4Address "10.240.242.2"}}{{$net.NetworkID}}{{end}}{{end}}{{end}}{{end}}' "$worker")
    gateway_net=$(docker inspect --format '{{range .NetworkSettings.Networks}}{{if eq .IPAddress "10.240.242.4"}}{{.NetworkID}}{{end}}{{end}}' "$gateway")
    [ -n "$worker_net" ] && [ "$worker_net" = "$gateway_net" ] || { echo 'Private gateway network mismatch' >&2; exit 1; }
    # Stream only the DB value to its existing gateway; never expand it into
    # shell variables/arguments or trace output (even if invoked with sh -x).
    template='{{range .Config.Env}}{{if eq (index (split . "=") 0) "DATABASE_URL"}}{{.}}{{end}}{{end}}'
    docker inspect --format "$template" "$worker" | docker exec -i "$gateway" python -c 'import hmac,os,sys; value=sys.stdin.read().rstrip("\n"); expected="DATABASE_URL="+os.environ.get("DATABASE_URL",""); sys.exit(0 if value and os.environ.get("DATABASE_URL") and hmac.compare_digest(value.encode(),expected.encode()) else 1)' || { echo 'Configured database mismatch' >&2; exit 1; }
    docker exec "$gateway" python deploy/egress/database_gateway.py --check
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
if [ "$profile" = --production ]; then
    docker exec "$worker" python deploy/egress/database_gateway.py --check-worker
    docker exec "$worker" python deploy/egress/smoke_check.py --production
elif [ "$profile" = go ]; then
    # Require both expected private bridges after repair, not only absence
    # of external networks. The runtime check also rejects default routes.
    set -- $networks
    [ "$#" -eq 2 ] || exit 1
    case " $* " in *" ${project}_worker-db "*) ;; *) exit 1;; esac
    case " $* " in *" ${project}_delivery-egress "*) ;; *) exit 1;; esac
    docker exec "$worker" /hookstride-data-plane check-worker-network
    sh "$(dirname "$0")/enforce_go_probe_isolation.sh" "$project" "$mode"
else
    docker exec "$worker" python deploy/egress/smoke_check.py
fi
