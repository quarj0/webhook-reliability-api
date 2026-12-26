"""Generate a nonpublishing build on a separately started classic rootless daemon."""
# ruff: noqa: E501 -- fixed reviewed shell command strings

import argparse
import re
import shlex
import sys
from pathlib import Path

from prepare_owner_local_build import generate as generate_build
from prepare_owner_local_build import require

# Executed using the isolated Python system interpreter (no user-site/PYTHONPATH).
# Tests execute these exact bytes against real local directory mode mutations.
DATA_GUARD = """import os
import stat
import sys
from pathlib import Path

outer = Path(sys.argv[1])
store = Path(sys.argv[2])
if store != outer / "store":
    raise SystemExit("Unexpected nested Docker data path")
dev = None
for path, modes in ((outer, {0o700}), (store, {0o700, 0o710})):
    info = path.stat(follow_symlinks=False)
    if path.resolve(strict=True) != path or not stat.S_ISDIR(info.st_mode):
        raise SystemExit("Docker data path is not a canonical directory")
    if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) not in modes:
        raise SystemExit("Unexpected private Docker data owner or mode")
    if set(os.listxattr(path, follow_symlinks=False)) & {
        "system.posix_acl_access", "system.posix_acl_default",
    }:
        raise SystemExit("Unexpected ACL on private Docker data")
    if dev is not None and info.st_dev != dev:
        raise SystemExit("Docker data store must remain on the same local disk")
    dev = info.st_dev
"""


def generate(raw, revised, root, data_root):
    # No user-controlled shell, symlink or remote socket. Runtime ownership
    # and daemon identity are checked again by the generated script.
    require(re.fullmatch(r"/run/user/[0-9]+/hookstride-bridge-[a-zA-Z0-9]{8,32}", root))
    require(
        re.fullmatch(
            r"/home/[A-Za-z0-9._-]+/\.cache/hookstride-bridge-data-[a-zA-Z0-9]{8,32}", data_root
        )
    )
    uid = root.split("/")[3]
    require(uid != "0")
    build = generate_build(raw, revised)
    original = 'test -z "$' + '{DOCKER_HOST:-}"\ntest "$(docker context show)" = default'
    check = (
        f"""test "$(id -u)" = {uid}
test -z "$"""
        + """{DOCKER_HOST:-}"
test -z "$"""
        + f"""{{DOCKER_CONTEXT:-}}"
ISOLATED_ROOT={shlex.quote(root)}
ISOLATED_DATA={shlex.quote(data_root)}
test "$(readlink -f "$HOME")/.cache/$(basename "$ISOLATED_DATA")" = "$ISOLATED_DATA"
test "$(readlink -f "$ISOLATED_DATA")" = "$ISOLATED_DATA"
ISOLATED_STORE="$ISOLATED_DATA/store"
verify_data_directory() {{
    python3 -I - "$ISOLATED_DATA" "$ISOLATED_STORE" <<'PRIVATE_DATA_GUARD'
{DATA_GUARD}
PRIVATE_DATA_GUARD
}}
verify_data_directory
case "$(findmnt -n -o FSTYPE --target "$ISOLATED_DATA")" in
    ext4|xfs|btrfs|zfs|f2fs) ;;
    *) echo "Isolated data requires local disk, not temporary/network storage" >&2; exit 1 ;;
esac
test "$(findmnt -n -o FSTYPE --target "$ISOLATED_STORE")" = "$(findmnt -n -o FSTYPE --target "$ISOLATED_DATA")"
test "$(df -PB1 "$ISOLATED_STORE" | awk 'NR==2 {{print $4}}')" -ge 8589934592
test "$(readlink -f "$ISOLATED_ROOT")" = "$ISOLATED_ROOT"
test "$(stat -c '%u:%a' "$ISOLATED_ROOT")" = "{uid}:700"
test -S "$ISOLATED_ROOT/docker.sock"
test "$(stat -c '%u' "$ISOLATED_ROOT/docker.sock")" = {uid}
export DOCKER_HOST="unix://$ISOLATED_ROOT/docker.sock"
verify_daemon() {{
    docker info --format '{{{{json .}}}}' | jq -e --arg data "$ISOLATED_STORE" '
        .DockerRootDir == $data and
        (.Driver == "overlay2" or .Driver == "fuse-overlayfs" or .Driver == "vfs") and
        ([.DriverStatus[]? | select(.[0]=="driver-type" and .[1]=="io.containerd.snapshotter.v1")]|length==0) and
        ([.SecurityOptions[]? | select(.=="name=rootless")]|length==1)' >/dev/null
}}
verify_daemon"""
    )
    require(build.count(original) == 1)
    build = build.replace(original, check)
    require(build.count('RECIPE_HELPER="$RECIPE_HELPER" GIT_CONFIG_NOSYSTEM=1') == 1)
    build = build.replace(
        'RECIPE_HELPER="$RECIPE_HELPER" GIT_CONFIG_NOSYSTEM=1',
        'RECIPE_HELPER="$RECIPE_HELPER" DOCKER_HOST="$DOCKER_HOST" ISOLATED_ROOT="$ISOLATED_ROOT" ISOLATED_DATA="$ISOLATED_DATA" ISOLATED_STORE="$ISOLATED_STORE" GIT_CONFIG_NOSYSTEM=1',
    )
    # The scrubbed environment invokes the same explicit socket; revalidate
    # before pulling any authenticated private base.
    marker = 'test "$(gh api user --jq .login)" = quarj0\nexport PYTHONNOUSERSITE=1'
    require(build.count(marker) == 1)
    # Recheck exact private data guard inside the credential-scrubbed context.
    data_function = check[check.index("verify_data_directory()") : check.index("\ncase ")]
    build = build.replace(
        marker, marker + "\n" + data_function + "\n" + check[check.index("verify_daemon()") :]
    )
    # Report a line number only; never echo commands or credential-bearing output.
    build = build.replace(
        "set -Eeuo pipefail\nset +x",
        'set -Eeuo pipefail\nset +x\ntrap \'printf "Local build guard failed at line %s; no publication attempted.\\n" "$LINENO" >&2\' ERR',
    )
    # A workstation must not receive privileged production R2 credentials.
    # This is ONLY an exact immutable base/postimage local rehearsal, not
    # historical evidence. The independent verifier must audit on its own
    # approved read-only context before any publication/admission.
    start = build.index('audit="$workdir/audit/scripts/ops/production_legacy_receipt_audit.py"')
    end = build.index("\nAUDIT\n", start) + len("\nAUDIT\n")
    build = (
        build[:start]
        + 'echo "Historical audit remains separately required; local build only."\n'
        + build[end:]
    )
    build = build.replace(
        'test "$' + '{1:-}" = verify-local-build-only',
        'test "$' + '{1:-}" = verify-isolated-build-only',
    ).replace(
        'test "$' + '{2:-}" = authorize-historical-read-audit-only',
        'test "$' + '{2:-}" = historical-audit-remains-separate',
    )
    # Keep registry credential storage isolated and avoid native helper
    # auto-detection in a previously empty config.
    needle = 'install -d -m0700 "$DOCKER_CONFIG"'
    require(build.count(needle) == 1)
    build = build.replace(
        needle,
        needle
        + '\numask 077\nprintf \'%s\\n\' \'{"auths":{"ghcr.io":{}}}\' > "$DOCKER_CONFIG/config.json"',
    )
    # The base has already passed its immutable registry/config/layer checks.
    # Probe its protected non-root execution before spending time on the
    # overlay build. Actual original pre/postimage verification remains intact.
    marker = 'print("PASS: Serving manifest identity and hosted platform config independently reconciled")\nPY\n\n)'
    require(build.count(marker) == 1)
    build = build.replace(
        marker,
        marker
        + """
echo "Checking isolated non-root runtime before overlay build."
docker run --rm --pull=never --network=none --read-only --cap-drop=ALL \
  --security-opt=no-new-privileges --user=10001:10001 --entrypoint=python "$BASE" \
  -IB -c 'import os; assert os.getuid() == 10001; print("PASS: isolated non-root runtime")'
""",
    )
    require(build.count('"docker", "run", "--rm", "--network=none"') == 1)
    build = build.replace(
        '"docker", "run", "--rm", "--network=none"',
        '"docker", "run", "--rm", "--pull=never", "--network=none"',
    )
    require("docker push" not in build and 'python3 -B -E -s "$audit"' not in build)
    return build


def main():
    p = argparse.ArgumentParser()
    p.add_argument("reviewed_workflow", type=Path)
    p.add_argument("--reviewed-source-revision", required=True)
    p.add_argument("--isolated-root", required=True)
    p.add_argument("--isolated-data-root", required=True)
    a = p.parse_args()
    sys.stdout.write(
        generate(
            a.reviewed_workflow.read_bytes(),
            a.reviewed_source_revision,
            a.isolated_root,
            a.isolated_data_root,
        )
    )


if __name__ == "__main__":
    main()
