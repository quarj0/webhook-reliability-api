"""Review-only one-use evidence consumption, never rollout admission.

The caller must independently enroll two distinct public keys, create the
challenge and expected pins on the trusted private verifier, and collect raw
immutable registry/host/history proof. No production caller or key is enrolled.
"""

import hashlib
import json
import re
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


def parse(raw):
    require(isinstance(raw, bytes) and 0 < len(raw) <= 64 * 1024)
    value = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_fields)
    require(isinstance(value, dict))
    return value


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
    host writer lock and durable SQLite file on trusted storage. Returned data
    is only rehearsal bookkeeping; no admission receipt or deployment grant.
    """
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
    require(not db.in_transaction)
    db.execute("BEGIN IMMEDIATE")
    try:
        db.execute(
            """CREATE TABLE IF NOT EXISTS owner_rehearsal_consumption (
                nonce TEXT PRIMARY KEY,
                manifest TEXT NOT NULL UNIQUE,
                observation_sha256 TEXT NOT NULL,
                consumed_at TEXT NOT NULL
            )"""
        )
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
