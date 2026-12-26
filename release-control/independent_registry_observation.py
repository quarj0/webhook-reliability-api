"""Read-only postpublication observation on a separate classic verifier."""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from observe_private_registry import observe
from owner_attestation import canonical
from registry_roundtrip_observation import CONFIG, PACKAGE, observe_roundtrip
from retained_bridge_release import CONTROL, CONTROL_REV, verify_package_inventory

DIGEST = re.compile(r"sha256:[a-f0-9]{64}")


def require(condition):
    if not condition:
        raise ValueError("Independent immutable registry observation refused")


def read(args):
    return subprocess.check_output(
        args, stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30
    )


def report(actor, source, digest, tag, data):
    require(actor.casefold() != "quarj0")
    require(data != "/home/quarjo/.cache/hookstride-bridge-data-cDYhbg4O/store")
    require(DIGEST.fullmatch(digest) and re.fullmatch(r"owner-bridge-[0-9]{10}-[0-9]{18,30}", tag))
    require(re.fullmatch(r"[a-f0-9]{40}", source))
    require(
        re.fullmatch(
            r"unix:///run/user/[0-9]+/hookstride-bridge-[A-Za-z0-9]{8,32}/docker\.sock",
            os.environ.get("DOCKER_HOST", ""),
        )
    )
    require(os.getuid() != 0 and not os.environ.get("DOCKER_CONTEXT"))
    require(
        re.fullmatch(
            r"/home/[A-Za-z0-9._-]+/\.cache/hookstride-bridge-data-[A-Za-z0-9]{8,32}/store", data
        )
    )
    require(Path(data).resolve(strict=True) == Path(data))
    require(
        Path(data).parent.stat().st_uid == os.getuid()
        and Path(data).parent.stat().st_mode & 0o077 == 0
    )
    info = json.loads(read(["docker", "info", "--format", "{{json .}}"]))
    require(info["DockerRootDir"] == data)
    require(
        info["Driver"] in {"overlay2", "vfs", "fuse-overlayfs"}
        and "name=rootless" in info["SecurityOptions"]
    )
    require(["driver-type", "io.containerd.snapshotter.v1"] not in info["DriverStatus"])
    for repo, expected in (("quarj0/webhook-reliability-api", source), (CONTROL, CONTROL_REV)):
        require(
            read(["gh", "api", f"repos/{repo}/git/ref/heads/main", "--jq", ".object.sha"])
            .decode()
            .strip()
            == expected
        )
    observed = observe(actor, 3, digest)
    require(observed["actor"].casefold() == actor.casefold())
    records = observed["inventory"]["versions"]
    new = [v for v in records if v["tags"] == [tag] and v["name"] == digest]
    require(len(new) == 1)
    prior = {**observed["inventory"], "versions": [v for v in records if v not in new]}
    prior_hash = verify_package_inventory(prior)
    image = json.loads(read(["docker", "image", "inspect", f"{PACKAGE}@{digest}"]))
    require(isinstance(image, list) and len(image) == 1 and image[0]["Id"] == CONFIG)
    layers = image[0]["RootFS"]["Layers"]
    proof = observe_roundtrip(digest, layers)
    require(observe(actor, 3, digest) == observed)
    return {
        "kind": "independent-registry-roundtrip-observation-review-only",
        "source_revision": source,
        "observer_actor": observed["actor"],
        "control_revision": CONTROL_REV,
        "manifest": digest,
        "config": CONFIG,
        "tag": tag,
        "ordered_diff_ids": layers,
        "prior_inventory_sha256": prior_hash,
        "current_inventory_sha256": hashlib.sha256(canonical(observed["inventory"])).hexdigest(),
        "anonymous_denied": True,
        "manual_acl_review_required": True,
        "roundtrip": proof,
        "runtime_proof_requires_reviewed_launcher": True,
        "deployment_authorized": False,
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--actor", required=True)
    p.add_argument("--source", required=True)
    p.add_argument("--digest", required=True)
    p.add_argument("--tag", required=True)
    p.add_argument("--data-root", required=True)
    a = p.parse_args()
    try:
        root = Path(__file__).resolve().parents[1]
        sys.path.insert(0, str(root / "scripts" / "ops"))
        print(json.dumps(report(a.actor, a.source, a.digest, a.tag, a.data_root), sort_keys=True))
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError):
        print("Independent immutable registry observation refused.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
