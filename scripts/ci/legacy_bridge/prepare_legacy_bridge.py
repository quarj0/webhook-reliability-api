"""Prepare a local, exact two-file OCI overlay context; never builds or publishes."""

import argparse
import hashlib
import json
import re
import subprocess
from pathlib import Path

LEGACY = "4552257e5bde3a27531fddf874589ad0f4b36532"
RUN = 49189382812
JOB = 151323146947
RUNTIME = re.compile(
    r"ghcr\.io/quarj0/hookstride-production-django@sha256:[0-9a-f]{64}"
)
SHA = re.compile(r"[0-9a-f]{40}")
FILES = {
    "apps/billing/refunds.py": (
        "legacy-refund-verify.patch",
        "f04b648713559186fc73805ca6ba5b5e0c31a943a499a7c28146f04a233ef9bb",
        "730126c2d93c416f67b4ff963895d97ca59f445796fc8958b3073f27709f3cdf",
        "8bbbc438386a6b76b4a14aa8b22a732989224300ce61322d685105cb76aafff7",
    ),
    "apps/controlplane/templates/dashboard/billing.html": (
        "legacy-pending-ui.patch",
        "cdc4eb85232c6591db179f6c2c3a71187e7c94713421eea7be3e1217ce8f3196",
        "af54566c8503dfa7e77e195c29e828ad3e62703f14161b101041c7519de7cd77",
        "f48bdd66341e725dd7fddb6290b9be30749ac9e465d83031f507321e66be3c77",
    ),
}


def digest(value):
    return hashlib.sha256(value).hexdigest()


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def prepare(repo, patches, output, legacy_base, bridge_revision, platform):
    require(
        RUNTIME.fullmatch(legacy_base),
        "base must be the historic approved digest namespace",
    )
    require(
        SHA.fullmatch(bridge_revision) and bridge_revision != LEGACY,
        "distinct exact bridge SHA",
    )
    require(platform in {"linux/amd64", "linux/arm64"}, "unsupported platform")
    expected_commit = (
        subprocess.check_output(
            ["git", "-C", str(repo), "rev-parse", f"{LEGACY}^{{commit}}"]
        )
        .decode()
        .strip()
    )
    require(expected_commit == LEGACY, "exact historical Git object is unavailable")
    require(not output.exists() and not output.is_symlink(), "context must be fresh")
    content = {}
    for relative, (name, patch_hash, base_hash, final_hash) in FILES.items():
        base = subprocess.check_output(
            ["git", "-C", str(repo), "show", f"{LEGACY}:{relative}"]
        )
        patch = (patches / name).read_bytes()
        require(digest(base) == base_hash, "exact old file differs")
        require(digest(patch) == patch_hash, "reviewed patch bytes differ")
        content[relative] = (base, patch, final_hash)
    output.mkdir(mode=0o700)
    for relative, (base, _, _) in content.items():
        old = output / relative
        old.parent.mkdir(parents=True, exist_ok=True)
        old.write_bytes(base)
    for relative, (_, patch, final_hash) in content.items():
        subprocess.run(
            ["git", "apply", "--check", "-"], cwd=output, input=patch, check=True
        )
        subprocess.run(["git", "apply", "-"], cwd=output, input=patch, check=True)
        require(
            digest((output / relative).read_bytes()) == final_hash, "postimage differs"
        )
    actual = {
        p.relative_to(output).as_posix() for p in output.rglob("*") if p.is_file()
    }
    require(actual == set(FILES), "unexpected context file")
    recipe = {
        "schema": "hookstride-legacy-bridge-recipe-v1",
        "legacy_revision": LEGACY,
        "legacy_historical_run": RUN,
        "legacy_historical_docker_job": JOB,
        "legacy_base": legacy_base,
        "bridge_revision": bridge_revision,
        "platform": platform,
        "overlay": {path: FILES[path][3] for path in sorted(FILES)},
        "patches": {path: FILES[path][1] for path in sorted(FILES)},
    }
    recipe_json = (
        json.dumps(recipe, sort_keys=True, separators=(",", ":")) + "\n"
    ).encode()
    recipe_hash = digest(recipe_json)
    dockerfile = (
        f"FROM --platform={platform} {legacy_base}\n"
        f'LABEL org.opencontainers.image.revision="{bridge_revision}" '
        f'io.hookstride.legacy.bridge.recipe.sha256="{recipe_hash}" '
        f'io.hookstride.legacy.bridge.base.revision="{LEGACY}"\n'
        + "".join(
            f"COPY --chown=10001:10001 --chmod=0444 {path} /app/{path}\n"
            for path in sorted(FILES)
        )
    )
    (output / "Dockerfile").write_text(dockerfile)
    (output / ".dockerignore").write_text(
        "*\n!apps/\n!apps/**/\n" + "".join("!" + p + "\n" for p in sorted(FILES))
    )
    (output / "recipe.json").write_bytes(recipe_json)
    return recipe_hash


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True, type=Path)
    parser.add_argument("--patches", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--legacy-base", required=True)
    parser.add_argument("--bridge-revision", required=True)
    parser.add_argument("--platform", required=True)
    args = parser.parse_args()
    print("Prepared local context, recipe SHA256:", prepare(**vars(args)))


if __name__ == "__main__":
    main()
