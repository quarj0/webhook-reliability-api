# ruff: noqa: E501 -- fixed protected runtime proof command
"""Independent bridge-only immutable hosted proof; never pulls old package."""

import argparse
import json
import os
import re
import secrets
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

from bridge_only_reconstruction import CONFIG, reconstruct
from registry_roundtrip_observation import docker_environment

PACKAGE = "ghcr.io/quarj0/hookstride-production-django-legacy-bridge"
BASE_CONFIG = "sha256:e93c973377c3d9dd0a0ec1838a0081b60ec4db7b657ba04647073381d5468626"
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
FILES = {
    "apps/billing/refunds.py": (
        "730126c2d93c416f67b4ff963895d97ca59f445796fc8958b3073f27709f3cdf",
        "8bbbc438386a6b76b4a14aa8b22a732989224300ce61322d685105cb76aafff7",
    ),
    "apps/controlplane/templates/dashboard/billing.html": (
        "af54566c8503dfa7e77e195c29e828ad3e62703f14161b101041c7519de7cd77",
        "f48bdd66341e725dd7fddb6290b9be30749ac9e465d83031f507321e66be3c77",
    ),
}


def require(condition):
    if not condition:
        raise ValueError("Bridge-only immutable hosted observation refused")


def docker(args, timeout=900):
    # Caller supplies only fixed proof commands and the dedicated bridge ref
    # or locally reconstructed config ID. No old registry pull.
    return subprocess.check_output(
        ["docker", *args],
        stdin=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=timeout,
        env=docker_environment(),
    )


def metadata(path):
    require(path.resolve() == path)
    info = path.stat(follow_symlinks=False)
    require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and info.st_nlink == 1)
    require(info.st_mode & 0o077 == 0)
    with path.open("rb") as stream:
        raw = stream.read(1024 * 1024 + 1)
    require(0 < len(raw) <= 1024 * 1024)
    return raw


def verify_runtime(digest, base_manifest, base_config, work):
    require(DIGEST.fullmatch(digest))
    require(os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted")
    require(os.environ.get("GITHUB_REPOSITORY") == "quarj0/hookstride-private-release-control")
    require(not os.environ.get("DOCKER_HOST") and not os.environ.get("DOCKER_CONTEXT"))
    driver = json.loads(docker(["info", "--format", "{{json .DriverStatus}}"], timeout=30))
    require(["driver-type", "io.containerd.snapshotter.v1"] not in driver)
    ref = f"{PACKAGE}@{digest}"
    from registry_roundtrip_observation import raw_manifest

    bridge_raw = raw_manifest(ref, digest)
    docker(["pull", "--platform", "linux/amd64", ref])
    bridge = json.loads(docker(["image", "inspect", ref]))[0]
    require(bridge["Id"] == CONFIG)
    archive = work / "bridge.tar"
    docker(["image", "save", "-o", str(archive), ref])
    restored = work / "historical-base.tar"
    tag = "hookstride-local-base-proof:" + secrets.token_hex(16)
    # Unique disposable local tag; no mutable registry tag or old package.
    exists = subprocess.run(
        ["docker", "image", "inspect", tag],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env=docker_environment(),
    )
    require(exists.returncode != 0)
    proof = reconstruct(
        base_manifest=base_manifest,
        base_config=base_config,
        bridge_manifest=bridge_raw,
        bridge_digest=digest,
        bridge_archive=archive,
        output=restored,
        local_tag=tag,
        expected_overlay={"app/" + path: hashes[1] for path, hashes in FILES.items()},
    )
    docker(["image", "load", "-i", str(restored)])
    base = json.loads(docker(["image", "inspect", tag]))[0]
    require(base["Id"] == BASE_CONFIG and base["RootFS"]["Layers"] == proof["base_diff_ids"])
    require(bridge["RootFS"]["Layers"] == proof["bridge_diff_ids"])
    for path, hashes in FILES.items():
        for image, wanted in ((tag, hashes[0]), (ref, hashes[1])):
            actual = (
                docker(
                    [
                        "run",
                        "--rm",
                        "--pull=never",
                        "--network=none",
                        "--read-only",
                        "--cap-drop=ALL",
                        "--security-opt=no-new-privileges",
                        "--user=10001:10001",
                        "--entrypoint=python",
                        image,
                        "-IB",
                        "-c",
                        "import hashlib,pathlib,sys; p=pathlib.Path(sys.argv[1]); print(hashlib.sha256(p.read_bytes()).hexdigest())",
                        "/app/" + path,
                    ],
                    timeout=30,
                )
                .decode()
                .strip()
            )
            require(actual == wanted)
    return {
        "kind": "bridge-only-private-registry-and-runtime-review-only",
        "manifest": digest,
        "config": CONFIG,
        "base_config": BASE_CONFIG,
        "base_diff_ids": proof["base_diff_ids"],
        "bridge_diff_ids": proof["bridge_diff_ids"],
        "roundtrip": proof["roundtrip"],
        "protected_pre_post_runtime": True,
        "old_base_registry_access": False,
        "deployment_authorized": False,
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--digest", required=True)
    p.add_argument("--base-manifest", type=Path, required=True)
    p.add_argument("--base-config", type=Path, required=True)
    a = p.parse_args()
    try:
        root = Path(__file__).resolve().parents[1]
        sys.path.insert(0, str(root / "scripts" / "ops"))
        with tempfile.TemporaryDirectory() as directory:
            result = verify_runtime(
                a.digest, metadata(a.base_manifest), metadata(a.base_config), Path(directory)
            )
        print(json.dumps(result, sort_keys=True))
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError):
        print("Bridge-only immutable hosted observation refused.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
