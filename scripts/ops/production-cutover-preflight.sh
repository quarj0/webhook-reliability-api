#!/usr/bin/env bash
# Read-only checks for the existing Hookstride production topology.
set -Eeuo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
unset DOCKER_CONTEXT DOCKER_HOST DOCKER_TLS_VERIFY DOCKER_CERT_PATH
project=d4nqvxmg57abggqkd2ijljnx
name=api.hookstride.com
origin=https://api.hookstride.com
socket=unix:///var/run/docker.sock
d() { docker --host "$socket" "$@"; }
fail() { printf 'BLOCKED: %s\n' "$*" >&2; exit 1; }
[[ $(id -u) == 0 && -S /var/run/docker.sock ]] || fail 'Run on the Coolify host in a private root session.'
listing=$(d ps -q --filter "label=com.docker.compose.project=$project" \
    --filter 'label=com.docker.compose.service=api') || fail 'Cannot inspect local Docker.'
mapfile -t api <<< "$listing"
[[ ${#api[@]} == 1 && ${api[0]} =~ ^[[:xdigit:]]{12,64}$ ]] || fail 'Expected exactly one running Compose API.'
proxy=$(d inspect --type container --format '{{.State.Running}}' coolify-proxy) || fail 'Cannot inspect the proxy.'
[[ $proxy == true ]] || fail 'Coolify proxy is not running.'
netfmt='{{range $name, $_ := .NetworkSettings.Networks}}{{println $name}}{{end}}'
api_nets=$(d inspect --type container --format "$netfmt" "${api[0]}")
proxy_nets=$(d inspect --type container --format "$netfmt" coolify-proxy)
common=$(comm -12 <(printf '%s\n' "$api_nets" | sort -u) \
    <(printf '%s\n' "$proxy_nets" | sort -u))
[[ -n $common ]] || fail 'The proxy and production API have no common Docker network.'
mounts=$(d inspect --type container \
    --format '{{range .Mounts}}{{println .Source .Destination}}{{end}}' coolify-proxy)
grep -Fxq '/data/coolify/proxy /traefik' <<< "$mounts" || fail 'Unexpected proxy configuration mount.'
args=$(d inspect --type container --format '{{range .Config.Cmd}}{{println .}}{{end}}' coolify-proxy)
grep -Fxqi -- '--providers.file.directory=/traefik/dynamic/' <<< "$args" ||
    grep -Fxqi -- '--providers.file.directory=/traefik/dynamic' <<< "$args" ||
    fail 'File provider directory is not configured as expected.'
# No traversal of symlinks or paths writable by untrusted users.
for p in /data /data/coolify /data/coolify/proxy /data/coolify/proxy/dynamic; do
    [[ -d $p && ! -L $p ]] || fail 'Missing or linked proxy directory.'
    meta=$(stat -c '%u:%g:%a' -- "$p")
    IFS=: read -r uid gid mode <<< "$meta"
    if [[ $uid == 0 ]] && (( !(8#$mode & 022) )); then
        continue
    fi
    [[ $p != /data && $uid == 9999 && $gid == 0 && $mode == 700 ]] ||
        fail 'Proxy directory ownership or permissions are not supported.'
done
for path in /ready/ /health/; do
    code=$(curl -q --noproxy '*' -sS -o /dev/null --write-out '%{http_code}' \
        --connect-timeout 3 --max-time 8 --proto '=https' "$origin$path") ||
        fail "Public request failed: $path"
    [[ $code == 200 ]] || fail "Public $path returned HTTP $code."
done
# Confirm local production Traefik serves the same hostname through TLS.
code=$(curl -q --noproxy '*' -sS -o /dev/null --write-out '%{http_code}' --connect-timeout 3 \
    --max-time 8 --proto '=https' --resolve "$name:443:127.0.0.1" "$origin/ready/") ||
    fail 'Could not verify local Traefik TLS and readiness.'
[[ $code == 200 ]] || fail "Local Traefik returned HTTP $code."
printf '%s\n' 'PASS: production proxy topology, public health and local readiness.' \
    'No changes made. Backup, migration, candidate, rollback and drain are separate gates.'
