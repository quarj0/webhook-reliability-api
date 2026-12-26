"""Read-only immutable registry roundtrip, on separate classic verifier only."""

import hashlib
import json
import os
import re
import subprocess
import tarfile
import tempfile
from pathlib import Path

PACKAGE = "ghcr.io/quarj0/hookstride-production-django-legacy-bridge"
BASE = (
    "ghcr.io/quarj0/hookstride-production-django@"
    "sha256:8bc1e01ef3e4df9b21e724f20020567ad8e9c51c19c38dd8ee2af7f225e6a30d"
)
CONFIG = "sha256:42c760e9a034b81af7d979005b0138ece26820f7069c0c9fff84afaf4396f52c"
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")


def require(condition):
    if not condition:
        raise ValueError("Immutable registry roundtrip refused")


def docker_environment():
    env = {"PATH": os.environ["PATH"], "HOME": os.environ["HOME"]}
    # Auth exists only in an explicitly isolated Docker config; no raw
    # GitHub token, historical metadata or arbitrary ambient override.
    for key in ("DOCKER_CONFIG", "DOCKER_HOST"):
        if key in os.environ:
            env[key] = os.environ[key]
    return env


def read_docker(args, timeout=900):
    # Only allowed read/pull/save commands against the explicitly isolated
    # daemon already verified by the launcher. No run/tag/push or host exec.
    require(
        (args[:3] == ["buildx", "imagetools", "inspect"])
        or args[:2] in (["image", "inspect"], ["image", "save"])
        or (args and args[0] == "pull")
    )
    return subprocess.check_output(
        ["docker", *args],
        stdin=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=timeout,
        env=docker_environment(),
    )


def raw_manifest(ref, expected):
    value = read_docker(["buildx", "imagetools", "inspect", "--raw", ref], timeout=90)

    def digest(raw):
        return "sha256:" + hashlib.sha256(raw).hexdigest()

    require(0 < len(value) <= 1024 * 1024 + 1)
    if value.endswith(b"\n") and digest(value) != expected:
        value = value[:-1]
    require(digest(value) == expected)
    return value


def config_bytes(path):
    with tarfile.open(path, "r:") as archive:
        docs = json.load(archive.extractfile("manifest.json"))
        require(len(docs) == 1)
        node = archive.getmember(docs[0]["Config"])
        require(node.isfile() and 0 < node.size <= 1 << 20)
        return archive.extractfile(node).read()


def observe_roundtrip(digest, verified_diff_ids):
    from production_legacy_bridge_roundtrip import verify_roundtrip

    require(DIGEST.fullmatch(digest))
    bridge = f"{PACKAGE}@{digest}"
    base_digest = BASE.rsplit("@", 1)[1]
    with tempfile.TemporaryDirectory() as work:
        directory = Path(work)
        base_raw = raw_manifest(BASE, base_digest)
        bridge_raw = raw_manifest(bridge, digest)
        read_docker(["pull", "--platform", "linux/amd64", bridge])
        read_docker(["image", "save", "-o", str(directory / "base.tar"), BASE])
        read_docker(["image", "save", "-o", str(directory / "bridge.tar"), bridge])
        return verify_roundtrip(
            base_manifest=base_raw,
            base_config=config_bytes(directory / "base.tar"),
            bridge_manifest=bridge_raw,
            bridge_config=config_bytes(directory / "bridge.tar"),
            pushed_manifest_digest=digest,
            built_config_id=CONFIG,
            built_diff_ids=verified_diff_ids,
        )
