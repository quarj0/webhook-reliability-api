"""Owner-global pre-enrolled publication journal; never auto-created by writer."""

import argparse
import fcntl
import hashlib
import json
import os
import re
import secrets
import sqlite3
import stat
import subprocess
import sys
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

from owner_attestation import canonical
from owner_rehearsal_gate import require, require_durable_ledger
from retained_bridge_release import CONFIG, parse, validate_observer_pins

AUTHORITY = Path("/home/quarjo/.config/hookstride-release/authority")
ANCHOR_NAME = "publication-enrollment.json"
LEDGER_NAME = "publication-reservations.sqlite"
TABLES = (
    """CREATE TABLE publication_identity (
        anchor_sha256 TEXT NOT NULL PRIMARY KEY
    )""",
    """CREATE TABLE publication_challenges (
        nonce TEXT NOT NULL PRIMARY KEY,
        anchor_sha256 TEXT NOT NULL,
        issued_at TEXT NOT NULL,
        consumed_at TEXT
    )""",
    """CREATE TABLE publication_reservations (
        nonce TEXT NOT NULL PRIMARY KEY,
        config TEXT NOT NULL UNIQUE,
        tag TEXT NOT NULL UNIQUE,
        plan_hash TEXT NOT NULL,
        reserved_at TEXT NOT NULL,
        published_digest TEXT
    )""",
)
PIN_FIELDS = {
    "owner_key_hex",
    "owner_pin",
    "observer_key_hex",
    "observer_pin",
    "host_key_hex",
    "host_key_pin",
    "trusted_source",
    "trusted_host_pin",
    "observer_actor",
    "native_observer",
    "control_revision",
    "config",
}


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def private_directory(path):
    require(path.resolve(strict=True) == path)
    info = path.stat(follow_symlinks=False)
    require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid())
    require(stat.S_IMODE(info.st_mode) == 0o700)
    require(
        not set(os.listxattr(path, follow_symlinks=False))
        & {
            "system.posix_acl_access",
            "system.posix_acl_default",
        }
    )


def private_stat(path):
    require(path.resolve(strict=True) == path)
    info = path.stat(follow_symlinks=False)
    require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and info.st_nlink == 1)
    require(stat.S_IMODE(info.st_mode) == 0o600)
    require(
        not set(os.listxattr(path, follow_symlinks=False))
        & {
            "system.posix_acl_access",
            "system.posix_acl_default",
        }
    )
    return info


def private_raw(path, maximum=64 * 1024):
    expected = private_stat(path)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        actual = os.fstat(stream.fileno())
        require((expected.st_dev, expected.st_ino) == (actual.st_dev, actual.st_ino))
        value = stream.read(maximum + 1)
    require(0 < len(value) <= maximum)
    return value


def validate_pins(pins):
    require(set(pins) == PIN_FIELDS)
    values = []
    for name, pin in (
        ("owner_key_hex", "owner_pin"),
        ("observer_key_hex", "observer_pin"),
        ("host_key_hex", "host_key_pin"),
    ):
        require(re.fullmatch(r"[a-f0-9]{64}", pins[name]))
        raw = bytes.fromhex(pins[name])
        require(sha(raw) == pins[pin])
        values.append(raw)
    require(len(set(values)) == 3)
    require(re.fullmatch(r"[a-f0-9]{40}", pins["trusted_source"]))
    require(re.fullmatch(r"[a-f0-9]{64}", pins["trusted_host_pin"]))
    validate_observer_pins(
        pins["observer_actor"], pins["control_revision"], pins["native_observer"]
    )
    require(pins["config"] == CONFIG)


@contextmanager
def locked_authority():
    private_directory(AUTHORITY.parent)
    private_directory(AUTHORITY)
    fd = os.open(AUTHORITY, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        current = AUTHORITY.stat(follow_symlinks=False)
        opened = os.fstat(fd)
        require((current.st_dev, current.st_ino) == (opened.st_dev, opened.st_ino))
        yield
        current = AUTHORITY.stat(follow_symlinks=False)
        require((current.st_dev, current.st_ino) == (opened.st_dev, opened.st_ino))
    finally:
        os.close(fd)


def validate_schema(db, anchor_hash):
    rows = db.execute("SELECT type,name,tbl_name,sql FROM sqlite_master").fetchall()
    actual = {"".join(r[3].split()).lower() for r in rows if r[0] == "table"}
    require(actual == {"".join(s.split()).lower() for s in TABLES})
    require(len(rows) == 8 and all(r[0] in {"table", "index"} for r in rows))
    require(
        db.execute("SELECT anchor_sha256 FROM publication_identity").fetchall() == [(anchor_hash,)]
    )


def verify_installed_native_workflow(pins, github):
    """Authenticated pre-enrollment check only; no private repo write/dispatch."""
    import base64

    from native_private_observer import REPO, SOURCE_REPO, WORKFLOW

    native = pins["native_observer"]
    control = pins["control_revision"]
    source = pins["trusted_source"]
    root = "/repos/" + REPO
    public = "/repos/" + SOURCE_REPO
    require(github.doc("/user")["login"] == "quarj0")
    for endpoint, expected_name, private, expected_revision in (
        (root, REPO, True, control),
        (public, SOURCE_REPO, False, source),
    ):
        repo = github.doc(endpoint)
        require(repo["full_name"] == expected_name and repo["private"] is private)
        require(repo["fork"] is False and repo["default_branch"] == "main")
        if private:
            require(repo["id"] == native["repository_id"] and type(repo["id"]) is int)
        require(github.doc(endpoint + "/git/ref/heads/main")["object"]["sha"] == expected_revision)
    require(
        github.doc(public + "/commits/" + native["tools_revision"])["sha"]
        == native["tools_revision"]
    )
    remote = github.doc(root + "/contents/" + WORKFLOW + "?ref=" + control)
    require(
        remote["type"] == "file" and remote["path"] == WORKFLOW and remote["encoding"] == "base64"
    )
    raw = base64.b64decode("".join(remote["content"].split()), validate=True)
    template = (
        Path(__file__).resolve().parent / "templates/private-bridge-observer.yml"
    ).read_bytes()
    require(raw == template and sha(raw) == native["workflow_sha256"])
    require(("TOOLS_SHA: " + native["tools_revision"]).encode() in raw)
    workflow = github.doc(root + "/actions/workflows/private-bridge-observer.yml")
    require(workflow["path"] == WORKFLOW and workflow["state"] == "active")
    require(type(workflow["id"]) is int and workflow["id"] == native["workflow_id"])
    require(github.doc(root + "/git/ref/heads/main")["object"]["sha"] == control)
    require(github.doc(public + "/git/ref/heads/main")["object"]["sha"] == source)


def enroll(pins):
    validate_pins(pins)
    with locked_authority():
        anchor_path = AUTHORITY / ANCHOR_NAME
        ledger = AUTHORITY / LEDGER_NAME
        require(not os.path.lexists(anchor_path) and not os.path.lexists(ledger))
        if pins["native_observer"] is not None:
            from native_private_observer import GitHub

            verify_installed_native_workflow(pins, GitHub())
        # Both files are created only by explicit enrollment, never by writer.
        fd = os.open(ledger, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
        os.close(fd)
        info = private_stat(ledger)
        anchor = {
            "kind": "owner-global-publication-enrollment-v1",
            "enrollment_id": secrets.token_hex(32),
            "journal_device": info.st_dev,
            "journal_inode": info.st_ino,
            "pins": pins,
        }
        raw = canonical(anchor)
        fingerprint = sha(raw)
        with sqlite3.connect(ledger) as db:
            require_durable_ledger(db)
            db.execute("BEGIN IMMEDIATE")
            for ddl in TABLES:
                db.execute(ddl)
            db.execute("INSERT INTO publication_identity VALUES(?)", (fingerprint,))
            validate_schema(db, fingerprint)
            db.commit()
        from operator_signing import write_new

        write_new(anchor_path, raw)
        return fingerprint


@contextmanager
def open_enrolled():
    with locked_authority():
        raw = private_raw(AUTHORITY / ANCHOR_NAME)
        anchor = parse(raw)
        require(set(anchor) == {"kind", "enrollment_id", "journal_device", "journal_inode", "pins"})
        require(anchor["kind"] == "owner-global-publication-enrollment-v1")
        require(re.fullmatch(r"[a-f0-9]{64}", anchor["enrollment_id"]))
        validate_pins(anchor["pins"])
        digest = sha(raw)
        ledger = AUTHORITY / LEDGER_NAME
        info = private_stat(ledger)
        require((info.st_dev, info.st_ino) == (anchor["journal_device"], anchor["journal_inode"]))
        # mode=rw refuses missing/unprovisioned journal; never initialize here.
        with sqlite3.connect(f"file:{ledger}?mode=rw", uri=True) as db:
            require_durable_ledger(db)
            validate_schema(db, digest)
            recheck = private_stat(ledger)
            require((recheck.st_dev, recheck.st_ino) == (info.st_dev, info.st_ino))
            yield db, anchor["pins"], digest
            final = private_stat(ledger)
            require((final.st_dev, final.st_ino) == (info.st_dev, info.st_ino))
            require(private_raw(AUTHORITY / ANCHOR_NAME) == raw)


def issue_challenge(now):
    with open_enrolled() as (db, _pins, anchor_hash):
        nonce = secrets.token_hex(32)
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            "INSERT INTO publication_challenges VALUES(?,?,?,NULL)",
            (nonce, anchor_hash, now.isoformat()),
        )
        db.commit()
        return {
            "challenge": nonce,
            "publication_enrollment_sha256": anchor_hash,
            "issued_at": now.isoformat(),
        }


def require_challenge(db, anchor_hash, nonce, now):
    row = db.execute(
        "SELECT anchor_sha256,issued_at,consumed_at FROM publication_challenges WHERE nonce=?",
        (nonce,),
    ).fetchone()
    require(row is not None and row[0] == anchor_hash and row[2] is None)
    issued = datetime.fromisoformat(row[1])
    require(issued.tzinfo is not None and timedelta(0) <= now - issued <= timedelta(minutes=15))


def reserve(db, anchor_hash, nonce, plan, now):
    require_durable_ledger(db)
    require(plan["publication_enrollment_sha256"] == anchor_hash)
    db.execute("BEGIN IMMEDIATE")
    try:
        validate_schema(db, anchor_hash)
        require_challenge(db, anchor_hash, nonce, now)
        db.execute(
            "INSERT INTO publication_reservations VALUES(?,?,?,?,?,NULL)",
            (nonce, plan["config"], plan["new_tag"], sha(canonical(plan)), now.isoformat()),
        )
        changed = db.execute(
            "UPDATE publication_challenges SET consumed_at=? WHERE nonce=? AND consumed_at IS NULL",
            (now.isoformat(), nonce),
        )
        require(changed.rowcount == 1)
        db.commit()
    except BaseException:
        db.rollback()
        raise


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--action", choices=("enroll", "issue-challenge"), required=True)
    p.add_argument("--confirm", required=True)
    p.add_argument("--pins", type=Path)
    a = p.parse_args()
    try:
        if a.action == "enroll":
            require(a.confirm == "owner-reviewed-one-time-global-publication-enrollment")
            print(json.dumps({"publication_enrollment_sha256": enroll(parse(private_raw(a.pins)))}))
        else:
            require(a.confirm == "verifier-approved-fresh-publication-challenge")
            print(json.dumps(issue_challenge(datetime.now(UTC)), sort_keys=True))
    except (OSError, ValueError, TypeError, KeyError, sqlite3.Error, subprocess.SubprocessError):
        print(
            "Global publication authority refused; never recreate/reset after uncertainty.",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
