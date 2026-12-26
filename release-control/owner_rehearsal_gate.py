"""Review-only one-use evidence consumption, never rollout admission.

The caller must independently enroll two distinct public keys, create the
challenge and expected pins on the trusted private verifier, and collect raw
immutable registry/host/history proof. No production caller or key is enrolled.
"""

import hashlib
import json
import os
import re
import stat
from datetime import UTC, datetime, timedelta

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from owner_attestation import canonical, verify_owner_attestation

HASH = re.compile(r"[0-9a-f]{64}")
SHA = re.compile(r"[0-9a-f]{40}")
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
SERVING_REVISION = "4552257e5bde3a27531fddf874589ad0f4b36532"
SERVING_MANIFEST = "sha256:8bc1e01ef3e4df9b21e724f20020567ad8e9c51c19c38dd8ee2af7f225e6a30d"
DIFF_IDS = "417c562df8535efc0371d4c0312072c741d554be93a2d66de311ac72e05022b3"
OWNER_DOMAIN = b"Hookstride owner-local rehearsal authorization v1\x00"
OBSERVER_DOMAIN = b"Hookstride independent observer rehearsal evidence v1\x00"


def require(condition):
    if not condition:
        raise ValueError("Owner-local rehearsal evidence refused")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def unique_fields(pairs):
    result = {}
    for key, val in pairs:
        require(key not in result)
        result[key] = val
    return result


def reject_number(_value):
    # This version has no numeric fields. In particular reject nonfinite
    # literals and exponent overflow instead of accepting Python extensions.
    raise ValueError("Unexpected numeric evidence value")


def parse(raw):
    require(type(raw) is bytes and 0 < len(raw) <= 64 * 1024)
    try:
        value = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=unique_fields,
            parse_constant=reject_number,
            parse_float=reject_number,
            parse_int=reject_number,
        )
    except RecursionError as exc:
        raise ValueError("Evidence nesting too deep") from exc
    require(isinstance(value, dict))
    pending = [(value, 0)]
    while pending:
        item, depth = pending.pop()
        require(depth <= 12)
        if isinstance(item, dict):
            pending.extend((child, depth + 1) for child in item.values())
        elif isinstance(item, list):
            pending.extend((child, depth + 1) for child in item)
    require(raw == canonical(value))
    return value


def require_durable_ledger(db):
    require(not db.in_transaction)
    databases = db.execute("PRAGMA database_list").fetchall()
    require(len(databases) == 1 and databases[0][1] == "main")
    filename = databases[0][2]
    require(isinstance(filename, str) and os.path.isabs(filename))
    require(os.path.realpath(filename) == filename)
    info = os.stat(filename)
    require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and info.st_nlink == 1)
    require(info.st_mode & 0o077 == 0)
    parent = os.path.dirname(filename)
    parent_info = os.stat(parent)
    require(stat.S_ISDIR(parent_info.st_mode) and parent_info.st_uid == os.getuid())
    require(parent_info.st_mode & 0o077 == 0)
    for path in (filename, parent):
        require(
            not set(os.listxattr(path, follow_symlinks=False))
            & {
                "system.posix_acl_access",
                "system.posix_acl_default",
            }
        )
    require(
        db.execute("PRAGMA journal_mode").fetchone()[0].lower()
        in {
            "delete",
            "truncate",
            "persist",
            "wal",
        }
    )
    require(db.execute("PRAGMA synchronous").fetchone()[0] in {2, 3})


LEDGER_SCHEMA = """CREATE TABLE owner_rehearsal_consumption (
    nonce TEXT NOT NULL PRIMARY KEY,
    manifest TEXT NOT NULL UNIQUE,
    observation_sha256 TEXT NOT NULL,
    consumed_at TEXT NOT NULL
)"""


def require_ledger_schema(db):
    # The verifier owns a dedicated database. Never trust an existing table
    # created with weaker constraints or a trigger that discards insertions.
    rows = db.execute(
        "SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY type,name"
    ).fetchall()
    tables = [row for row in rows if row[0] == "table"]
    require(
        len(tables) == 1
        and tables[0][1:3]
        == (
            "owner_rehearsal_consumption",
            "owner_rehearsal_consumption",
        )
    )
    require("".join(tables[0][3].split()).lower() == "".join(LEDGER_SCHEMA.split()).lower())
    require(len(rows) == 3 and all(row[0] in {"table", "index"} for row in rows))
    indexes = db.execute("PRAGMA index_list('owner_rehearsal_consumption')").fetchall()
    require(len(indexes) == 2)
    columns = {}
    for _, name, unique, origin, partial in indexes:
        require(unique == 1 and partial == 0 and origin in {"pk", "u"})
        require(re.fullmatch(r"sqlite_autoindex_owner_rehearsal_consumption_[12]", name))
        info = db.execute(f"PRAGMA index_info('{name}')").fetchall()
        require(len(info) == 1 and origin not in columns)
        columns[origin] = info[0][2]
    require(columns == {"pk": "nonce", "u": "manifest"})


def fresh(instant, now, limit):
    dt = datetime.fromisoformat(instant)
    require(dt.tzinfo is not None and now.tzinfo is not None)
    require(timedelta(0) <= now.astimezone(UTC) - dt.astimezone(UTC) <= limit)


def verify_signature(document, signature, domain, public_key, pin):
    require(type(public_key) is bytes and len(public_key) == 32)
    require(type(signature) is bytes and len(signature) == 64)
    require(sha(public_key) == pin)
    Ed25519PublicKey.from_public_bytes(public_key).verify(signature, domain + canonical(document))


def consume_review_evidence(
    db,
    *,
    authorization,
    authorization_sig,
    owner_document,
    publication_sig,
    observation,
    observation_sig,
    owner_key,
    owner_pin,
    observer_key,
    observer_pin,
    trusted_challenge,
    trusted_expected,
    now,
):
    """Consume a fresh challenge exactly once in trusted verifier-owned SQLite.

    `trusted_expected` is locally configured from verified current refs, desired
    runtime receipt, host identity and independent actual registry observation,
    not taken from owner/observer JSON. The caller must use an exclusive trusted
    host writer lock and durable SQLite file on trusted local storage (not
    tmpfs/network storage). SQLite mode and file checks are enforced but
    cannot prove physical storage/fsync behavior. Returned data
    is only rehearsal bookkeeping; no admission receipt or deployment grant.
    """
    # The public evidence boundary only accepts bounded canonical raw bytes.
    authorization = parse(authorization)
    owner_document = parse(owner_document)
    observation = parse(observation)
    require(owner_pin != observer_pin)
    require(
        set(authorization) == {"kind", "nonce", "owner_document_sha256", "issued_at"}
        and authorization["kind"] == "owner-local-rehearsal-authorization-v1"
        and HASH.fullmatch(authorization["nonce"])
        and authorization["nonce"] == trusted_challenge
        and authorization["owner_document_sha256"] == sha(canonical(owner_document))
    )
    fresh(authorization["issued_at"], now, timedelta(minutes=15))
    verify_signature(authorization, authorization_sig, OWNER_DOMAIN, owner_key, owner_pin)
    require(
        set(observation)
        == {
            "kind",
            "nonce",
            "owner_document_sha256",
            "observed_publication",
            "source_revision",
            "control_revision",
            "desired_runtime_sha256",
            "host_pin_sha256",
            "serving_revision",
            "serving_manifest",
            "serving_diff_ids_sha256",
            "historical_observation_sha256",
            "acl_observation_sha256",
            "anonymous_denied",
            "issued_at",
        }
        and observation["kind"] == "independent-owner-local-rehearsal-observation-v1"
        and observation["nonce"] == trusted_challenge
        and observation["owner_document_sha256"] == sha(canonical(owner_document))
        and observation["anonymous_denied"] is True
        and observation["serving_revision"] == SERVING_REVISION
        and observation["serving_manifest"] == SERVING_MANIFEST
        and observation["serving_diff_ids_sha256"] == DIFF_IDS
        and observation["source_revision"] == owner_document["source_revision"]
        and observation["control_revision"] == owner_document["control_revision"]
    )
    fresh(observation["issued_at"], now, timedelta(minutes=15))
    require(all(SHA.fullmatch(observation[k]) for k in ("source_revision", "control_revision")))
    pins = (
        "source_revision",
        "control_revision",
        "desired_runtime_sha256",
        "host_pin_sha256",
        "historical_observation_sha256",
        "acl_observation_sha256",
    )
    require(set(trusted_expected) == set(pins))
    require(all(observation[k] == trusted_expected[k] for k in pins))
    require(all(HASH.fullmatch(observation[k]) for k in pins[2:]))
    verify_signature(observation, observation_sig, OBSERVER_DOMAIN, observer_key, observer_pin)
    verified = verify_owner_attestation(
        owner_document,
        publication_sig,
        owner_public_key=owner_key,
        enrolled_fingerprint=owner_pin,
        independently_verified=observation["observed_publication"],
        now=now,
    )
    require(DIGEST.fullmatch(verified["manifest"]))
    # Side effects occur ONLY after exact independent verification. SQLite
    # serializes concurrent consumption, never overwrites an existing nonce.
    require_durable_ledger(db)
    db.execute("BEGIN IMMEDIATE")
    try:
        db.execute(LEDGER_SCHEMA.replace("CREATE TABLE ", "CREATE TABLE IF NOT EXISTS ", 1))
        require_ledger_schema(db)
        db.execute(
            """INSERT INTO owner_rehearsal_consumption
               (nonce, manifest, observation_sha256, consumed_at)
               VALUES (?, ?, ?, ?)""",
            (trusted_challenge, verified["manifest"], sha(canonical(observation)), now.isoformat()),
        )
        db.commit()
    except BaseException:
        db.rollback()
        raise
    return {
        "kind": "owner-local-rehearsal-challenge-consumed-review-only",
        "manifest": verified["manifest"],
        "deployment_authorized": False,
    }
