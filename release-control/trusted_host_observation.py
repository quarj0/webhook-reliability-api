"""Read-only historical receipt and serving-route evidence; no admission."""

import argparse
import hashlib
import json
import os
import re
import stat
import sys
from datetime import UTC, datetime
from pathlib import Path

REQUIRED = frozenset(
    {
        "HOOKSTRIDE_GITHUB_READ_TOKEN",
        "HOOKSTRIDE_RELEASE_R2_ENDPOINT",
        "HOOKSTRIDE_RELEASE_R2_BUCKET",
        "HOOKSTRIDE_RELEASE_R2_READ_ACCESS_KEY_ID",
        "HOOKSTRIDE_RELEASE_R2_READ_SECRET_ACCESS_KEY",
    }
)
CONFIG = Path("/root/.config/hookstride/api-rollout.env")
LEGACY = "4552257e5bde3a27531fddf874589ad0f4b36532"
MANIFEST = "sha256:8bc1e01ef3e4df9b21e724f20020567ad8e9c51c19c38dd8ee2af7f225e6a30d"
DIFF_IDS = "417c562df8535efc0371d4c0312072c741d554be93a2d66de311ac72e05022b3"
IMAGE = f"ghcr.io/quarj0/hookstride-production-django@{MANIFEST}"
SHA = re.compile(r"[0-9a-f]{40}")
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")


def require(condition):
    if not condition:
        raise ValueError("Trusted historical/serving observation refused")


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def parse_read_config(raw):
    """Conservative assignment subset; no shell eval or unrelated secrets."""
    require(isinstance(raw, bytes) and 0 < len(raw) <= 128 * 1024)
    values = {}
    for text in raw.decode("utf-8").splitlines():
        key, sep, value = text.strip().partition("=")
        if key not in REQUIRED:
            continue
        require(sep and key not in values)
        value = value.strip()
        if value[:1] in {"'", '"'}:
            require(len(value) >= 2 and value[-1] == value[0])
            value = value[1:-1]
        # These five exact scoped credential/bucket values don't need shell
        # escaping or expansion. Refuse any ambiguity rather than evaluating.
        require(
            value and value.isascii() and not any(c.isspace() or c in "\\\"'\x00" for c in value)
        )
        values[key] = value
    require(set(values) == REQUIRED)
    return values


def read_config(path=CONFIG):
    require(path.resolve() == path)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_uid == 0 and info.st_nlink == 1)
        require(info.st_mode & 0o077 == 0)
        return parse_read_config(stream.read(128 * 1024 + 1))


def verify_layers(layers):
    require(isinstance(layers, list) and len(layers) == 7)
    require(all(isinstance(layer, str) and DIGEST.fullmatch(layer) for layer in layers))
    require(sha((json.dumps(layers, separators=(",", ":")) + "\n").encode()) == DIFF_IDS)


def serving_observation():
    """Pinned route and old private Django image; never Docker exec or write."""
    from production_deploy_shadow import (
        HOST_HOME,
        ShadowHost,
        _active_revision,
        _check_layout,
        _docker_field,
        _run,
    )
    from production_route_transaction import PRODUCTION_ROUTE, _read_route, identify

    _check_layout(PRODUCTION_ROUTE)
    for name in ("pending-managed-rollout", "pending-full-stack-rollout.json"):
        require(not os.path.lexists(HOST_HOME / name))
    raw, _ = _read_route(PRODUCTION_ROUTE)
    slot = identify(raw)
    require(slot.endswith("-" + LEGACY[:7]))
    require(_active_revision(slot) == LEGACY)
    container_id = _docker_field(slot, "{{json .Id}}")
    require(isinstance(container_id, str) and re.fullmatch(r"[0-9a-f]{64}", container_id))
    require(_docker_field(slot, "{{json .Image}}") == MANIFEST)
    docker = ["/usr/bin/docker", "--host", "unix:///var/run/docker.sock"]
    driver_status = json.loads(_run(docker + ["info", "--format", "{{json .DriverStatus}}"]))
    require(["driver-type", "io.containerd.snapshotter.v1"] in driver_status)
    image_prefix = docker + ["image", "inspect", "--format"]

    def field(template):
        return json.loads(_run(image_prefix + [template, MANIFEST]))

    require(field("{{json .Id}}") == MANIFEST)
    require(IMAGE in field("{{json .RepoDigests}}"))
    require(field('{{json (index .Config.Labels "org.opencontainers.image.revision")}}') == LEGACY)
    verify_layers(field("{{json .RootFS.Layers}}"))
    require(ShadowHost().public_healthy(slot))
    require(_read_route(PRODUCTION_ROUTE)[0] == raw)
    require(_docker_field(slot, "{{json .Id}}") == container_id)
    require(_active_revision(slot) == LEGACY)
    host_id = Path("/etc/machine-id").read_bytes().strip()
    require(re.fullmatch(rb"[0-9a-f]{32}", host_id))
    return {
        "host_pin_sha256": sha(b"Hookstride trusted host observation v1\x00" + host_id),
        "route_sha256": sha(raw),
        "serving_slot": slot,
        "serving_container_id": container_id,
        "serving_revision": LEGACY,
        "serving_manifest": MANIFEST,
        "serving_diff_ids_sha256": DIFF_IDS,
        "serving_driver_type": "io.containerd.snapshotter.v1",
        "origin_and_public_health": True,
    }


def observe(reviewed_source, config):
    from production_legacy_receipt_audit import audit
    from production_receipt_r2 import ReleaseBucket
    from verify_production_candidate import GitHub

    require(SHA.fullmatch(reviewed_source))
    github = GitHub(config["HOOKSTRIDE_GITHUB_READ_TOKEN"])
    bucket = ReleaseBucket(
        config["HOOKSTRIDE_RELEASE_R2_ENDPOINT"],
        config["HOOKSTRIDE_RELEASE_R2_BUCKET"],
        config["HOOKSTRIDE_RELEASE_R2_READ_ACCESS_KEY_ID"],
        config["HOOKSTRIDE_RELEASE_R2_READ_SECRET_ACCESS_KEY"],
        "READ",
    )
    ref = github.metadata("/git/ref/heads/main")
    require(ref.get("object", {}).get("sha") == reviewed_source)
    before = serving_observation()
    history = audit(github, bucket)
    require(history["image"] == IMAGE and history["revision"] == LEGACY)
    require(github.metadata("/git/ref/heads/main") == ref)
    require(serving_observation() == before)
    doc = {
        "kind": "trusted-host-historical-serving-observation-review-only",
        "deployment_authorized": False,
        "reviewed_source_revision": reviewed_source,
        "historical": history,
        "serving": before,
        "observed_at": datetime.now(UTC).isoformat(),
    }
    return {
        "evidence": doc,
        "evidence_sha256": sha(
            (json.dumps(doc, sort_keys=True, separators=(",", ":")) + "\n").encode()
        ),
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--reviewed-source-revision", required=True)
    p.add_argument("--confirm", required=True)
    args = p.parse_args()
    try:
        require(os.geteuid() == 0 and args.confirm == "historical-serving-read-only")
        root = Path(__file__).resolve().parent.parent
        # Source archive must be root-owned and private. Wrapper separately
        # verifies exact Git commit and archives only reviewed paths.
        info = root.stat()
        require(info.st_uid == 0 and info.st_mode & 0o077 == 0)
        ops = root / "scripts" / "ops"
        require(ops.resolve() == ops)
        sys.path.insert(0, str(ops))
        result = observe(args.reviewed_source_revision, read_config())
    # fmt: off -- system host Python 3.12 requires parentheses (PEP 758 is 3.14+).
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, AttributeError):
        # fmt: on
        print("Trusted historical/serving audit refused; no host changes made.", file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
