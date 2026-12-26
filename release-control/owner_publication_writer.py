# ruff: noqa: E501 -- fixed command and proof strings
"""Review-only executable for a separately authorized owner registry write.

Never installed or run by CI. The retained-image launcher runs full immutable
image proof first, inside the isolated rootless daemon. No deployment grant.
"""

import argparse
import hashlib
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

from observe_private_registry import observe
from owner_attestation import canonical
from owner_rehearsal_gate import require, require_durable_ledger
from prepare_retained_bridge_check import CONFIG, DATA
from retained_bridge_release import CONTROL, CONTROL_REV, MARKER, PACKAGE, review_publication_plan

BASE = "ghcr.io/quarj0/hookstride-production-django@sha256:8bc1e01ef3e4df9b21e724f20020567ad8e9c51c19c38dd8ee2af7f225e6a30d"
DIGEST = re.compile(r"sha256:[a-f0-9]{64}")
UID = "1000"
JOURNAL = """CREATE TABLE publication_reservations (
    nonce TEXT NOT NULL PRIMARY KEY,
    config TEXT NOT NULL UNIQUE,
    tag TEXT NOT NULL UNIQUE,
    plan_hash TEXT NOT NULL,
    reserved_at TEXT NOT NULL,
    published_digest TEXT
)"""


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


def refs(source):
    require(run(["gh", "api", "user", "--jq", ".login"]).decode().strip() == "quarj0")
    for repo, expected in (("quarj0/webhook-reliability-api", source), (CONTROL, CONTROL_REV)):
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


def load_plan(directory, inventory, source, now):
    from retained_bridge_release import parse

    trust = parse(private_file(directory / "trust.json"))
    require(
        set(trust)
        == {
            "owner_key_hex",
            "owner_pin",
            "observer_key_hex",
            "observer_pin",
            "trusted_source",
            "trusted_host_pin",
            "trusted_challenge",
        }
    )
    require(trust["trusted_source"] == source)
    owner = private_file(directory / "owner.json")
    observer = private_file(directory / "observer.json")
    result = review_publication_plan(
        owner_raw=owner,
        owner_signature=private_file(directory / "owner.signature", 64),
        observer_raw=observer,
        observer_signature=private_file(directory / "observer.signature", 64),
        owner_key=bytes.fromhex(trust["owner_key_hex"]),
        owner_pin=trust["owner_pin"],
        observer_key=bytes.fromhex(trust["observer_key_hex"]),
        observer_pin=trust["observer_pin"],
        trusted_source=source,
        trusted_host_pin=trust["trusted_host_pin"],
        trusted_inventory=inventory,
        trusted_challenge=trust["trusted_challenge"],
        now=now,
    )
    require(result["publication_authorized"] is False and result["deployment_authorized"] is False)
    return result, trust["trusted_challenge"]


def reserve(db, nonce, plan, now):
    require_durable_ledger(db)
    db.execute("BEGIN IMMEDIATE")
    try:
        db.execute(JOURNAL.replace("CREATE TABLE ", "CREATE TABLE IF NOT EXISTS ", 1))
        rows = db.execute("SELECT type,name,tbl_name,sql FROM sqlite_master").fetchall()
        tables = [r for r in rows if r[0] == "table"]
        require(len(rows) == 4 and len(tables) == 1 and tables[0][1] == "publication_reservations")
        require("".join(tables[0][3].split()).lower() == "".join(JOURNAL.split()).lower())
        require(all(r[0] in {"table", "index"} for r in rows))
        db.execute(
            "INSERT INTO publication_reservations VALUES(?,?,?,?,?,NULL)",
            (
                nonce,
                plan["config"],
                plan["new_tag"],
                hashlib.sha256(canonical(plan)).hexdigest(),
                now.isoformat(),
            ),
        )
        db.commit()
    except BaseException:
        db.rollback()
        raise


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
    refs(source)
    built_layers = check_daemon()
    before = observe("quarj0", 2, MARKER)["inventory"]
    plan, nonce = load_plan(directory, before, source, datetime.now(UTC))
    require(plan["config"] == CONFIG and plan["package"] == PACKAGE)
    target = f"{PACKAGE}:{plan['new_tag']}"
    # Interactive owner approval, separate from the local build and signed
    # plan. No stdin scripts, environment toggles, or implicit approval.
    owner_confirm(target)
    refs(source)
    require(check_daemon() == built_layers)
    require(observe("quarj0", 2, MARKER)["inventory"] == before)
    plan2, nonce2 = load_plan(directory, before, source, datetime.now(UTC))
    require(plan2 == plan and nonce2 == nonce)
    journal = directory / "publication-reservations.sqlite"
    try:
        fd = os.open(journal, os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_WRONLY, 0o600)
        os.close(fd)
    except FileExistsError:
        pass
    info = journal.stat(follow_symlinks=False)
    require(journal.resolve(strict=True) == journal and stat.S_ISREG(info.st_mode))
    require(
        info.st_uid == os.getuid() and info.st_nlink == 1 and stat.S_IMODE(info.st_mode) == 0o600
    )
    require(
        not set(os.listxattr(journal, follow_symlinks=False))
        & {
            "system.posix_acl_access",
            "system.posix_acl_default",
        }
    )
    with sqlite3.connect(journal) as db:
        reserve(db, nonce, plan, datetime.now(UTC))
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
        refs(source)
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
