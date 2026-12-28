#!/bin/sh
# Host-side staging probe repair; never grant the probe Docker socket access.
set -eu
project=$1
mode=$2
case "$project" in ''|*[!a-zA-Z0-9_-]*) echo 'Invalid Compose project' >&2; exit 2;; esac
case "$mode" in --inspect|--repair) ;; *) exit 2;; esac

probes=$(docker ps -aq --filter "label=com.docker.compose.project=$project" --filter 'label=com.docker.compose.service=go-destination-probe')
set -- $probes
[ "$#" -eq 1 ] || { echo 'Expected exactly one Go staging destination probe' >&2; exit 1; }
probe=$1
[ "$(docker inspect --format '{{index .Config.Labels "com.docker.compose.project"}}' "$probe")" = "$project" ]
[ "$(docker inspect --format '{{index .Config.Labels "com.docker.compose.service"}}' "$probe")" = go-destination-probe ]
[ "$(docker inspect --format '{{json .Config.Cmd}}' "$probe")" = '["serve-probes"]' ]
[ "$(docker inspect --format '{{range .Config.Env}}{{if eq . "HOOKSTRIDE_GO_DELIVERY_EGRESS_PROXY=http://hookstride-go-delivery-egress:3128"}}staging{{end}}{{end}}' "$probe")" = staging ]

# Docker Compose uses a pre-created internal dashboard bridge. Check its
# alias on the probe rather than guessing a configurable bridge name.
check_topology() {
    networks=$(docker inspect --format '{{range $name,$net := .NetworkSettings.Networks}}{{$name}}{{println}}{{end}}' "$probe")
    injected=0
    egress=0
    dashboard=0
    for network in $networks; do
        internal=$(docker network inspect --format '{{.Internal}}' "$network")
        if [ "$network" = "${project}_delivery-egress" ] && [ "$internal" = true ]; then
            egress=$((egress + 1))
        elif [ "$internal" = true ]; then
            aliases=$(docker inspect --format "{{range (index .NetworkSettings.Networks \"$network\").Aliases}}{{println .}}{{end}}" "$probe")
            printf '%s\n' "$aliases" | grep -Fxq hookstride-go-destination-probe || return 1
            dashboard=$((dashboard + 1))
        elif [ "$network" = "$project" ] && [ "$internal" = false ]; then
            injected=$((injected + 1))
        else
            echo 'Unexpected Go probe network; refusing to change it' >&2
            return 1
        fi
    done
    [ "$egress:$dashboard" = 1:1 ] || { echo 'Expected internal dashboard and delivery-egress bridges' >&2; return 1; }
}

check_topology
if [ "$injected" -ne 0 ]; then
    [ "$mode" = --repair ] || { echo 'Go probe has a platform-added external network' >&2; exit 1; }
    # The selected running probe is not a public Coolify endpoint and retains
    # both required internal networks. Stop before disconnect to avoid races.
    docker stop "$probe" >/dev/null
    docker network disconnect --force "$project" "$probe"
    docker start "$probe" >/dev/null
fi
check_topology
[ "$injected" -eq 0 ]
docker exec "$probe" /hookstride-data-plane check-worker-network
# Allow the server a brief bounded startup interval after repair.
i=0
until docker exec "$probe" /hookstride-data-plane check-probe-health >/dev/null 2>&1; do
    i=$((i + 1))
    [ "$i" -lt 10 ] || { echo 'Go delegated probe readiness failed' >&2; exit 1; }
    sleep 1
done
echo 'PASS: Go staging probe network isolation and delegated readiness'
