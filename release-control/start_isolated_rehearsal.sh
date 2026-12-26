#!/usr/bin/env bash
# Owner-local isolated classic daemon only. Never a deployment host.
set -Eeuo pipefail
set +x
mode="$1"
source_revision="$2"
[[ "$mode" = verify-rootless-preflight-only || "$mode" = verify-isolated-nonpublishing-build ]]
[[ "$source_revision" =~ ^[a-f0-9]{40}$ ]]
uid=$(id -u)
test "$uid" != 0
test "$XDG_RUNTIME_DIR" = "/run/user/$uid"
test "$(stat -c '%u:%a' "$XDG_RUNTIME_DIR")" = "$uid:700"
test -z "${DOCKER_HOST:-}"
test -z "${DOCKER_CONTEXT:-}"
for c in dockerd-rootless.sh rootlesskit newuidmap newgidmap docker jq findmnt uv systemctl; do
    command -v "$c" >/dev/null
done
# Rootless runc needs the real owner's user-systemd bus for delegated scopes.
# Never inherit an arbitrary bus address or fall back to the system bus.
user=$(id -un)
user_bus="/run/user/$uid/bus"
test -S "$user_bus"
test "$(readlink -f "$user_bus")" = "$user_bus"
test "$(stat -c %u "$user_bus")" = "$uid"
user_bus_address="unix:path=$user_bus"
env -i PATH="$PATH" HOME="$HOME" USER="$user" LOGNAME="$user" \
XDG_RUNTIME_DIR="/run/user/$uid" DBUS_SESSION_BUS_ADDRESS="$user_bus_address" \
systemctl --user is-active --quiet dbus.service
echo "PASS: owner user-session D-Bus active; no system service changed."
for ids in /etc/subuid /etc/subgid; do
    awk -F: -v u="$(id -un)" -v i="$uid" '
      $1==u || $1==i {n+=$3} END {exit !(n>=65536)}
    ' "$ids"
done
test "$(readlink -f "$HOME")" = "$HOME"
[[ "$HOME" =~ ^/home/[A-Za-z0-9._-]+$ ]]
mkdir -p -- "$HOME/.cache"
test "$(readlink -f "$HOME/.cache")" = "$HOME/.cache"
test "$(stat -c %u "$HOME/.cache")" = "$uid"
cache_mode=$(stat -c %a "$HOME/.cache")
(( (8#$cache_mode & 8#022) == 0 ))
case "$(findmnt -n -o FSTYPE --target "$HOME/.cache")" in
    ext4|xfs|btrfs|zfs|f2fs) ;;
    *) echo "Local disk required; refusing temporary/network storage" >&2; exit 1 ;;
esac
test "$(df -PB1 "$HOME/.cache" | awk 'NR==2 {print $4}')" -ge 8589934592
umask 077
runtime=$(mktemp -d "$XDG_RUNTIME_DIR/hookstride-bridge-XXXXXXXX")
data=$(mktemp -d "$HOME/.cache/hookstride-bridge-data-XXXXXXXX")
test "$(stat -c '%u:%a' "$runtime")" = "$uid:700"
test "$(stat -c '%u:%a' "$data")" = "$uid:700"
mkdir -m0700 "$runtime/state" "$runtime/client" "$data/store"
# Docker may change its own nested store to 0710; outer directory must stay
# owner-private. Reject inherited POSIX ACLs before starting the daemon.
python3 -I - "$data" "$data/store" <<'PRIVATE_DATA_GUARD'
import os
import stat
import sys
from pathlib import Path
outer, store = map(Path, sys.argv[1:])
for path in (outer, store):
    info = path.stat(follow_symlinks=False)
    if path.resolve(strict=True) != path or not stat.S_ISDIR(info.st_mode):
        raise SystemExit("Invalid private data directory")
    if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
        raise SystemExit("Invalid private data owner or mode")
    if set(os.listxattr(path, follow_symlinks=False)) & {
        "system.posix_acl_access", "system.posix_acl_default",
    }:
        raise SystemExit("Unexpected ACL on private data directory")
if outer.stat().st_dev != store.stat().st_dev:
    raise SystemExit("Nested Docker store must stay on the same disk")
PRIVATE_DATA_GUARD
jq -n --arg data "$data/store" --arg exec "$runtime/exec" --arg pid "$runtime/daemon.pid" '
    {"data-root":$data,"exec-root":$exec,"pidfile":$pid,
      features:{"containerd-snapshotter":false},"storage-driver":"overlay2",
      "bridge":"none","iptables":false,"ip6tables":false}
' > "$runtime/daemon.json"
pid=
finish() {
    if test -n "$pid"; then
        # Only the child started by this script; never the system Docker PID.
        if jobs -pr | grep -Fxq -- "$pid"; then
            kill "$pid" 2>/dev/null || true
        fi
        wait "$pid" 2>/dev/null || true
    fi
    printf '%s\n' "Private rehearsal directories retained (no automatic deletion):" "$runtime" "$data"
}
trap finish EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
env -i PATH="$PATH" HOME="$HOME" USER="$user" LOGNAME="$user" \
XDG_RUNTIME_DIR="$runtime/state" DBUS_SESSION_BUS_ADDRESS="$user_bus_address" \
DOCKERD_ROOTLESS_ROOTLESSKIT_STATE_DIR="$runtime/rootlesskit" \
dockerd-rootless.sh --config-file "$runtime/daemon.json" --host "unix://$runtime/docker.sock" \
  >"$runtime/daemon.log" 2>&1 &
pid=$!
ok=false
for _ in $(seq 1 60); do
    kill -0 "$pid" 2>/dev/null || break
    if env -i PATH="$PATH" HOME="$HOME" DOCKER_CONFIG="$runtime/client" docker --host "unix://$runtime/docker.sock" info --format '{{json .}}' 2>/dev/null |
       jq -e --arg data "$data/store" '
         .DockerRootDir==$data and .Driver=="overlay2" and
         ([.DriverStatus[]?|select(.[0]=="driver-type" and .[1]=="io.containerd.snapshotter.v1")]|length==0) and
         ([.SecurityOptions[]?|select(.=="name=rootless")]|length==1)
       ' >/dev/null; then
        ok=true
        break
    fi
    sleep 1
done
if test "$ok" != true; then
    echo "Separate rootless classic startup refused. No registry operation attempted." >&2
    printf '%s\n' "Review the private daemon log locally: $runtime/daemon.log" >&2
    exit 1
fi
echo "PASS: separate owner-private rootless classic daemon, no default context changes."
if test "$mode" = verify-rootless-preflight-only; then
    echo "Preflight only. No authentication or image pull."
    exit 0
fi
# Execute only reviewed archived source and exact pinned original workflow.
here=$(cd -- "$(dirname -- "$0")" && pwd -P)
test -f "$here/prepare_isolated_build.py"
workflow="$here/../.github/workflows/release2-legacy-bridge-publication.yml"
test -f "$workflow"
uv run --no-sync --frozen python -B -E -s "$here/prepare_isolated_build.py" "$workflow" \
  --reviewed-source-revision "$source_revision" --isolated-root "$runtime" \
  --isolated-data-root "$data" > "$runtime/build.sh"
bash -n "$runtime/build.sh"
bash "$runtime/build.sh" verify-isolated-build-only historical-audit-remains-separate
echo "Nonpublishing build completed; fresh trusted historical audit remains separately required."

