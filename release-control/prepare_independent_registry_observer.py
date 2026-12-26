"""Generate independent read-only registry and exact protected payload proof."""

# ruff: noqa: E501 -- fixed reviewed shell command strings
import argparse
import hashlib
import re
import shlex
import sys
from pathlib import Path

from prepare_isolated_build import generate as isolated_generate
from prepare_owner_local_build import require
from prepare_retained_bridge_check import CONFIG, WRAPPER_SHA
from registry_roundtrip_observation import PACKAGE


def generate(raw, source, runtime, data, actor, digest, tag, archive):
    require(re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?", actor))
    require(actor.casefold() != "quarj0")
    require(data != "/home/quarjo/.cache/hookstride-bridge-data-cDYhbg4O")
    require(re.fullmatch(r"sha256:[a-f0-9]{64}", digest))
    require(re.fullmatch(r"owner-bridge-[0-9]{10}-[0-9]{18,30}", tag))
    require(re.fullmatch(r"/tmp/[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)?", archive))
    text = isolated_generate(raw, source, runtime, data)
    text = text.replace(
        'test "$(gh api user --jq .login)" = quarj0',
        f'test "$(gh api user --jq .login)" = {shlex.quote(actor)}',
    )
    text = text.replace(
        "docker login ghcr.io --username quarj0",
        f"docker login ghcr.io --username {shlex.quote(actor)}",
    )
    before = (
        'docker build --network=none --pull=false --platform "$PLATFORM" '
        '--iidfile "$work/bridge.id" "$work/context"\nbridge=$(cat "$work/bridge.id")'
    )
    require(text.count(before) == 1)
    bridge_ref = f"{PACKAGE}@{digest}"
    text = text.replace(
        before,
        f'docker pull --platform "$PLATFORM" {shlex.quote(bridge_ref)} >/dev/null\n'
        f"bridge=$(docker image inspect --format '{{{{.Id}}}}' {shlex.quote(bridge_ref)})\n"
        f'test "$bridge" = {CONFIG}\n'
        'echo "Independently verifying immutable registry bridge; no new build."',
    )
    marker = 'RECIPE_HELPER="$RECIPE_HELPER" DOCKER_HOST="$DOCKER_HOST"'
    require(text.count(marker) == 1)
    text = text.replace(marker, f"OBSERVER_ROOT={shlex.quote(archive)} " + marker)
    require(text.count("\nLOCAL\nsource_ref=") == 1)
    text = text.replace(
        "\nLOCAL\nsource_ref=",
        '\npython3 -B -E -s "$OBSERVER_ROOT/release-control/independent_registry_observation.py" '
        f"--actor {shlex.quote(actor)} --source {shlex.quote(source)} --digest {shlex.quote(digest)} "
        f'--tag {shlex.quote(tag)} --data-root "$ISOLATED_STORE"\nLOCAL\nsource_ref=',
    )
    text = text.replace("verify-isolated-build-only", "verify-independent-registry-only")
    text = text.replace(
        "verified-private-base-local-build-only",
        "verified-independent-private-registry-bridge-only",
    )
    text = text.replace(
        "Local build only; not a hosted publication or admission receipt.",
        "Independent read-only registry and protected runtime proof; no admission.",
    )
    require("docker push" not in text and "docker build --network" not in text)
    require("docker login ghcr.io --username quarj0" not in text)
    return text


def launcher(raw):
    require(hashlib.sha256(raw).hexdigest() == WRAPPER_SHA)
    text = raw.decode()
    text = text.replace(
        '[[ "$mode" = verify-rootless-preflight-only || "$mode" = verify-isolated-nonpublishing-build ]]',
        'test "$mode" = verify-independent-registry-only\n'
        'test "$6" = independent-read-only-registry-context-owner-approved\ntest "$7" = existing-old-base-read-authority-separately-verified',
    )
    text = text.replace(
        """if test "$mode" = verify-rootless-preflight-only; then
    echo "Preflight only. No authentication or image pull."
    exit 0
fi""",
        'echo "Independent isolated verifier started. Read-only immutable pulls only."',
    )
    text = text.replace(
        'test -f "$here/prepare_isolated_build.py"',
        'test -f "$here/prepare_independent_registry_observer.py"',
    )
    text = text.replace(
        '"$here/prepare_isolated_build.py" "$workflow" \\\n  --reviewed-source-revision "$source_revision" --isolated-root "$runtime" \\\n  --isolated-data-root "$data"',
        '"$here/prepare_independent_registry_observer.py" "$workflow" \\\n  --reviewed-source-revision "$source_revision" --isolated-root "$runtime" \\\n  --isolated-data-root "$data" --actor "$3" --digest "$4" --tag "$5" --archive "$(cd -- "$here/.." && pwd -P)"',
    )
    text = text.replace(
        'bash "$runtime/build.sh" verify-isolated-build-only historical-audit-remains-separate',
        'bash "$runtime/build.sh" verify-independent-registry-only historical-audit-remains-separate',
    )
    text = text.replace(
        "Nonpublishing build completed; fresh trusted historical audit remains separately required.",
        "Independent immutable registry proof completed; separate historical and admission gates remain.",
    )
    require("prepare_independent_registry_observer.py" in text and "--actor" in text)
    require("docker push" not in text)
    return text


def main():
    p = argparse.ArgumentParser()
    p.add_argument("input", type=Path)
    p.add_argument("--launcher", action="store_true")
    for name in (
        "reviewed-source-revision",
        "isolated-root",
        "isolated-data-root",
        "actor",
        "digest",
        "tag",
        "archive",
    ):
        p.add_argument("--" + name)
    a = p.parse_args()
    raw = a.input.read_bytes()
    if a.launcher:
        sys.stdout.write(launcher(raw))
    else:
        args = (
            a.reviewed_source_revision,
            a.isolated_root,
            a.isolated_data_root,
            a.actor,
            a.digest,
            a.tag,
            a.archive,
        )
        require(all(args))
        sys.stdout.write(generate(raw, *args))


if __name__ == "__main__":
    main()
