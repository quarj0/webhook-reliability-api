# ruff: noqa: E501 -- fixed command and proof strings
"""Review-only executable for a separately authorized owner registry write.

Never installed or run by CI. The retained-image launcher runs full immutable
image proof first, inside the isolated rootless daemon. No deployment grant.
"""

import argparse
import fcntl
import json
import os
import re
import sqlite3
import stat
import subprocess
import sys
import tarfile
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from global_publication_journal import open_enrolled, require_challenge, reserve
from observe_private_registry import observe
from owner_rehearsal_gate import require
from prepare_retained_bridge_check import CONFIG, DATA
from retained_bridge_release import CONTROL, MARKER, PACKAGE, review_publication_plan

BASE = "ghcr.io/quarj0/hookstride-production-django@sha256:8bc1e01ef3e4df9b21e724f20020567ad8e9c51c19c38dd8ee2af7f225e6a30d"
DIGEST = re.compile(r"sha256:[a-f0-9]{64}")
UID = "1000"


def private_file(path, maximum=64 * 1024):
    require(path.resolve() == path)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and info.st_nlink == 1)
        require(stat.S_IMODE(info.st_mode) == 0o600)
        require(
            not set(os.listxattr(path, follow_symlinks=False))
            & {
                "system.posix_acl_access",
                "system.posix_acl_default",
            }
        )
        result = stream.read(maximum + 1)
        require(0 < len(result) <= maximum)
        return result


def private_dir(directory):
    require(directory.resolve(strict=True) == directory)
    info = directory.stat(follow_symlinks=False)
    require(
        stat.S_ISDIR(info.st_mode)
        and info.st_uid == os.getuid()
        and stat.S_IMODE(info.st_mode) == 0o700
    )
    require(
        not set(os.listxattr(directory, follow_symlinks=False))
        & {
            "system.posix_acl_access",
            "system.posix_acl_default",
        }
    )


def run(args, timeout=90):
    # stderr deliberately not echoed, env already isolated by launcher. No
    # shell interpolation; never change default Docker socket or context.
    return subprocess.check_output(
        args, stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=timeout
    )


def refs(source, control_revision):
    require(run(["gh", "api", "user", "--jq", ".login"]).decode().strip() == "quarj0")
    for repo, expected in (("quarj0/webhook-reliability-api", source), (CONTROL, control_revision)):
        current = (
            run(["gh", "api", f"repos/{repo}/git/ref/heads/main", "--jq", ".object.sha"])
            .decode()
            .strip()
        )
        require(current == expected)
    source_doc = json.loads(run(["gh", "api", "repos/quarj0/webhook-reliability-api"]))
    require(
        source_doc["full_name"] == "quarj0/webhook-reliability-api"
        and source_doc["private"] is False
    )
    control = json.loads(run(["gh", "api", f"repos/{CONTROL}"]))
    require(
        control["full_name"] == CONTROL and control["private"] is True and control["fork"] is False
    )


def check_daemon():
    socket = os.environ.get("DOCKER_HOST", "")
    require(
        re.fullmatch(
            r"unix:///run/user/1000/hookstride-bridge-[A-Za-z0-9]{8,32}/docker\.sock", socket
        )
    )
    require(str(os.getuid()) == UID and not os.environ.get("DOCKER_CONTEXT"))
    info = json.loads(run(["docker", "info", "--format", "{{json .}}"]))
    require(info["DockerRootDir"] == DATA + "/store" and info["Driver"] == "overlay2")
    require("name=rootless" in info["SecurityOptions"])
    require(["driver-type", "io.containerd.snapshotter.v1"] not in info["DriverStatus"])
    image = json.loads(run(["docker", "image", "inspect", CONFIG]))
    require(isinstance(image, list) and len(image) == 1 and image[0]["Id"] == CONFIG)
    return image[0]["RootFS"]["Layers"]


def recheck_native_observer(signed_receipt, pins, inventory, github):
    """An observer signature is not a substitute for actual native GH evidence."""
    from native_private_observer import verify
    from retained_bridge_release import verify_native_receipt, verify_package_inventory

    native = pins["native_observer"]
    require(native is not None)
    actual = verify(
        github,
        run=signed_receipt["run_id"],
        attempt=signed_receipt["run_attempt"],
        job=signed_receipt["job_id"],
        artifact=signed_receipt["artifact_id"],
        source=pins["trusted_source"],
        control=pins["control_revision"],
        tools=native["tools_revision"],
        workflow_sha256=native["workflow_sha256"],
        actor="quarj0",
        mode="metadata",
        now=datetime.now(UTC),
    )
    require(
        {k: v for k, v in actual.items() if k != "verified_at"}
        == {k: v for k, v in signed_receipt.items() if k != "verified_at"}
    )
    observed = verify_native_receipt(
        actual, pins["trusted_source"], pins["control_revision"], native, datetime.now(UTC)
    )
    require(verify_package_inventory(observed) == verify_package_inventory(inventory))


def load_plan(directory, inventory, source, now, pins, anchor_hash):
    from retained_bridge_release import parse

    require(not os.path.lexists(directory / "trust.json"))
    require(pins["trusted_source"] == source)
    owner = private_file(directory / "owner.json")
    observer = private_file(directory / "observer.json")
    nonce = parse(owner)["nonce"]
    kwargs = dict(
        owner_raw=owner,
        owner_signature=private_file(directory / "owner.signature", 64),
        observer_raw=observer,
        observer_signature=private_file(directory / "observer.signature", 64),
        owner_key=bytes.fromhex(pins["owner_key_hex"]),
        owner_pin=pins["owner_pin"],
        observer_key=bytes.fromhex(pins["observer_key_hex"]),
        observer_pin=pins["observer_pin"],
        host_key=bytes.fromhex(pins["host_key_hex"]),
        host_key_pin=pins["host_key_pin"],
        trusted_source=source,
        trusted_host_pin=pins["trusted_host_pin"],
        trusted_observer_actor=pins["observer_actor"],
        trusted_control_revision=pins["control_revision"],
        trusted_native_observer=pins["native_observer"],
        trusted_enrollment_sha256=anchor_hash,
        trusted_inventory=inventory,
        trusted_challenge=nonce,
        now=now,
    )
    result = review_publication_plan(**kwargs)
    if pins["native_observer"] is not None:
        from native_private_observer import GitHub

        recheck_native_observer(parse(observer)["native_verification"], pins, inventory, GitHub())
        refs(source, pins["control_revision"])
        require(observe("quarj0", 2, MARKER)["inventory"] == inventory)
        # Recheck all signed documents after potentially slow authenticated
        # reads, not at the pre-network time. The writer calls load_plan
        # before typed approval and again immediately before reservation.
        kwargs["now"] = datetime.now(UTC)
        result = review_publication_plan(**kwargs)
    require(result["publication_authorized"] is False and result["deployment_authorized"] is False)
    return result, nonce


def verify_retained_lock():
    # FD 9 must be the canonical owner-private retained directory, and an
    # actual exclusive kernel lock must be held through registry mutation.
    outer = Path(DATA)
    private_dir(outer)
    opened = os.fstat(9)
    current = outer.stat(follow_symlinks=False)
    require(stat.S_ISDIR(opened.st_mode) and opened.st_uid == os.getuid())
    require((opened.st_dev, opened.st_ino) == (current.st_dev, current.st_ino))
    require(os.readlink("/proc/self/fd/9") == DATA)
    fcntl.flock(9, fcntl.LOCK_EX | fcntl.LOCK_NB)


def reverify_retained_proof(source):
    # Re-run exact protected base/config/layer/pre/postimage checks INSIDE
    # the writer. No environment marker can stand in for this execution.
    from prepare_retained_bridge_check import generate_check

    root = Path(__file__).resolve().parents[1]
    private_dir(root)
    socket = os.environ["DOCKER_HOST"]
    runtime = socket.removeprefix("unix://").removesuffix("/docker.sock")
    script = generate_check(
        (root / ".github/workflows/release2-legacy-bridge-publication.yml").read_bytes(),
        source,
        runtime,
    )
    result = subprocess.run(
        ["bash", "-s", "--", "verify-retained-bridge-only", "historical-audit-remains-separate"],
        input=script,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        env={"PATH": os.environ["PATH"], "HOME": os.environ["HOME"]},
        pass_fds=(9,),
        timeout=1800,
        check=True,
    )
    evidence = []
    for line in result.stdout.splitlines():
        if line.startswith("{"):
            record = json.loads(line)
            if record.get("kind") == "verified-private-base-retained-bridge-only":
                evidence.append(record)
    require(len(evidence) == 1)
    receipt = evidence[0]
    require(receipt["bridge_config_id"] == CONFIG and receipt["execution"] == "owner-local")
    require(receipt["published"] is False and receipt["deployment_authorized"] is False)
    verify_retained_lock()


def read_archive_config(path):
    with tarfile.open(path, "r:") as archive:
        docs = json.load(archive.extractfile("manifest.json"))
        require(len(docs) == 1)
        node = archive.getmember(docs[0]["Config"])
        require(node.isfile() and 0 < node.size <= 1 << 20)
        return archive.extractfile(node).read()


def raw_manifest(ref, expected):
    from production_legacy_bridge_roundtrip import digest

    raw = run(["docker", "buildx", "imagetools", "inspect", "--raw", ref])
    if raw.endswith(b"\n") and digest(raw) != expected:
        raw = raw[:-1]
    require(digest(raw) == expected)
    return raw


def verify_roundtrip(digest, built_layers):
    from production_legacy_bridge_roundtrip import verify_roundtrip as original

    ref = f"{PACKAGE}@{digest}"
    base_digest = BASE.rsplit("@", 1)[1]
    with tempfile.TemporaryDirectory() as work:
        directory = Path(work)
        base_manifest = raw_manifest(BASE, base_digest)
        bridge_manifest = raw_manifest(ref, digest)
        run(["docker", "pull", "--platform", "linux/amd64", ref], timeout=900)
        run(["docker", "image", "save", "-o", str(directory / "base.tar"), BASE], timeout=900)
        run(["docker", "image", "save", "-o", str(directory / "bridge.tar"), ref], timeout=900)
        return original(
            base_manifest=base_manifest,
            base_config=read_archive_config(directory / "base.tar"),
            bridge_manifest=bridge_manifest,
            bridge_config=read_archive_config(directory / "bridge.tar"),
            pushed_manifest_digest=digest,
            built_config_id=CONFIG,
            built_diff_ids=built_layers,
        )


def owner_confirm(target):
    with open("/dev/tty", "w") as tty:
        tty.write(
            f"Publish verified retained config {CONFIG} to {target}; no deployment. Type publish-retained-private-bridge-image-only: "
        )
        tty.flush()
    with open("/dev/tty") as tty:
        require(tty.readline().strip() == "publish-retained-private-bridge-image-only")


def publish(directory, source):
    private_dir(directory)
    verify_retained_lock()
    with open_enrolled() as (db, pins, anchor_hash):
        require(source == pins["trusted_source"])
        refs(source, pins["control_revision"])
        built_layers = check_daemon()
        before = observe("quarj0", 2, MARKER)["inventory"]
        plan, nonce = load_plan(directory, before, source, datetime.now(UTC), pins, anchor_hash)
        require_challenge(db, anchor_hash, nonce, datetime.now(UTC))
        require(plan["config"] == CONFIG and plan["package"] == PACKAGE)
        target = f"{PACKAGE}:{plan['new_tag']}"
        reverify_retained_proof(source)
        verify_retained_lock()
        owner_confirm(target)
        refs(source, pins["control_revision"])
        require(check_daemon() == built_layers)
        require(observe("quarj0", 2, MARKER)["inventory"] == before)
        plan2, nonce2 = load_plan(directory, before, source, datetime.now(UTC), pins, anchor_hash)
        require(plan2 == plan and nonce2 == nonce)
        verify_retained_lock()
        reserve(db, anchor_hash, nonce, plan, datetime.now(UTC))
        print(
            f"Reserved unique private bridge tag {plan['new_tag']}; if any uncertainty STOP, no retry."
        )
        run(["docker", "tag", CONFIG, target])
        output = run(["docker", "push", target], timeout=1800).decode()
        matches = re.findall(r"(?m)^.*digest: (sha256:[a-f0-9]{64}) size: [0-9]+[ \t]*$", output)
        require(len(matches) == 1)
        digest = matches[0]
        proof = verify_roundtrip(digest, built_layers)
        after = observe("quarj0", 3, digest)["inventory"]
        require(
            [v for v in after["versions"] if v["tags"] != [plan["new_tag"]]] == before["versions"]
        )
        tagged = [v for v in after["versions"] if v["tags"] == [plan["new_tag"]]]
        require(len(tagged) == 1 and tagged[0]["name"] == digest)
        refs(source, pins["control_revision"])
        changed = db.execute(
            "UPDATE publication_reservations SET published_digest=? WHERE nonce=? AND published_digest IS NULL",
            (digest, nonce),
        )
        require(changed.rowcount == 1)
        db.commit()
    return {
        "kind": "owner-local-private-bridge-publication-only",
        "source_revision": source,
        "tag": plan["new_tag"],
        "manifest": digest,
        "config": CONFIG,
        "roundtrip": proof,
        "publication_enrollment_sha256": anchor_hash,
        "independent_observer_required": True,
        "deployment_authorized": False,
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--reviewed-source-revision", required=True)
    p.add_argument("--plan-directory", type=Path, required=True)
    p.add_argument("--confirm", required=True)
    a = p.parse_args()
    try:
        require(a.confirm == "owner-reviewed-exclusive-registry-publication-only")
        require(re.fullmatch(r"[0-9a-f]{40}", a.reviewed_source_revision))
        root = Path(__file__).resolve().parents[1]
        private_dir(root)
        sys.path.insert(0, str(root / "scripts" / "ops"))
        print(json.dumps(publish(a.plan_directory, a.reviewed_source_revision), sort_keys=True))
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError, sqlite3.Error):
        print(
            "Owner registry publication refused or uncertain; retain journal and inspect metadata, never retry blindly.",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
