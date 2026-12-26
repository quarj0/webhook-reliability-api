"""Review-only retained-image verification; never publish or rebuild."""
# ruff: noqa: E501 -- fixed reviewed shell command strings

import argparse
import hashlib
import sys
from pathlib import Path

from prepare_isolated_build import generate as isolated_generate
from prepare_owner_local_build import require

CONFIG = "sha256:42c760e9a034b81af7d979005b0138ece26820f7069c0c9fff84afaf4396f52c"
DATA = "/home/quarjo/.cache/hookstride-bridge-data-cDYhbg4O"
PRIOR_RUNTIME = "/run/user/1000/hookstride-bridge-qFbEk92f"
WRAPPER_SHA = "6ea186860267770261b8b69e9e00b7cb9cfd5791c09bd8d343bbfb87bd8894f9"


def generate_check(workflow, source, runtime):
    out = isolated_generate(workflow, source, runtime, DATA)
    before = (
        'docker build --network=none --pull=false --platform "$PLATFORM" '
        '--iidfile "$work/bridge.id" "$work/context"\nbridge=$(cat "$work/bridge.id")'
    )
    require(out.count(before) == 1)
    out = out.replace(
        before,
        f"bridge={CONFIG}\n"
        'test "$(docker image inspect --format \'{{.Id}}\' "$bridge")" = "$bridge"\n'
        'echo "Re-verifying exact retained bridge config; no new build."',
    )
    out = out.replace("verify-isolated-build-only", "verify-retained-bridge-only")
    out = out.replace(
        "verified-private-base-local-build-only", "verified-private-base-retained-bridge-only"
    )
    out = out.replace(
        "Local build only; not a hosted publication or admission receipt.",
        "Exact retained bridge verification only; no build, publication or admission.",
    )
    require("docker build --network" not in out and "docker push" not in out)
    return out


def generate_launcher(raw):
    require(hashlib.sha256(raw).hexdigest() == WRAPPER_SHA)
    text = raw.decode()
    text = text.replace(
        "docker jq findmnt uv systemctl; do", "docker jq findmnt uv systemctl flock ps; do"
    )
    text = text.replace(
        '[[ "$mode" = verify-rootless-preflight-only || "$mode" = verify-isolated-nonpublishing-build ]]',
        'test "$mode" = verify-exclusive-retained-bridge-only\n'
        'test "$3" = owner-confirmed-isolated-store-exclusive',
    )
    text = text.replace(
        'data=$(mktemp -d "$HOME/.cache/hookstride-bridge-data-XXXXXXXX")',
        f"data={DATA}\nprior_runtime={PRIOR_RUNTIME}\n"
        'test "$HOME" = /home/quarjo\n'
        'test "$uid" = 1000\n'
        'test -d "$data"\ntest ! -L "$data"\n'
        'test ! -e "$prior_runtime/docker.sock"\ntest ! -L "$prior_runtime/docker.sock"\n'
        'if test -f "$prior_runtime/daemon.pid"; then\n'
        '  test ! -L "$prior_runtime/daemon.pid"\n  oldpid=$(cat "$prior_runtime/daemon.pid")\n'
        '  [[ "$oldpid" =~ ^[1-9][0-9]*$ ]]\n'
        '  if ps -p "$oldpid" -o pid= >/dev/null 2>&1; then\n'
        '    echo "Prior daemon PID still exists; refusing retained store" >&2; exit 1\n'
        "  fi\n"
        "fi\n"
        'exec 9<"$data"\n'
        "flock -n 9\n",
    )
    text = text.replace(
        'mkdir -m0700 "$runtime/state" "$runtime/client" "$data/store"',
        'mkdir -m0700 "$runtime/state" "$runtime/client"',
    )
    text = text.replace(
        "for path in (outer, store):",
        "for path, modes in ((outer, {0o700}), (store, {0o700, 0o710})):",
    )
    text = text.replace(
        "stat.S_IMODE(info.st_mode) != 0o700", "stat.S_IMODE(info.st_mode) not in modes"
    )
    text = text.replace(
        """if test "$mode" = verify-rootless-preflight-only; then
    echo "Preflight only. No authentication or image pull."
    exit 0
fi""",
        'echo "Exclusive retained store reopened; no new build authorized."',
    )
    text = text.replace(
        'test -f "$here/prepare_isolated_build.py"',
        'test -f "$here/prepare_retained_bridge_check.py"',
    )
    text = text.replace(
        '"$here/prepare_isolated_build.py" "$workflow" \\\n  --reviewed-source-revision "$source_revision" --isolated-root "$runtime" \\\n  --isolated-data-root "$data"',
        '"$here/prepare_retained_bridge_check.py" "$workflow" \\\n  --reviewed-source-revision "$source_revision" --isolated-root "$runtime"',
    )
    text = text.replace(
        'bash "$runtime/build.sh" verify-isolated-build-only historical-audit-remains-separate',
        'bash "$runtime/build.sh" verify-retained-bridge-only historical-audit-remains-separate',
    )
    text = text.replace(
        "Nonpublishing build completed; fresh trusted historical audit remains separately required.",
        "Retained exact bridge verification completed; no new build or publication.",
    )
    require('test "$mode" = verify-exclusive-retained-bridge-only' in text)
    require("prepare_retained_bridge_check.py" in text and "--isolated-data-root" not in text)
    require("docker push" not in text and "docker build --network" not in text)
    return text


def main():
    p = argparse.ArgumentParser()
    p.add_argument("input", type=Path)
    p.add_argument("--launcher", action="store_true")
    p.add_argument("--reviewed-source-revision")
    p.add_argument("--isolated-root")
    a = p.parse_args()
    raw = a.input.read_bytes()
    if a.launcher:
        sys.stdout.write(generate_launcher(raw))
    else:
        require(a.reviewed_source_revision and a.isolated_root)
        sys.stdout.write(generate_check(raw, a.reviewed_source_revision, a.isolated_root))


if __name__ == "__main__":
    main()
