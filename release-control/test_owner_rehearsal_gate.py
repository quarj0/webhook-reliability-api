"""Synthetic keys and trusted SQLite fixture only."""

import hashlib
import os
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import owner_attestation as oa
import owner_rehearsal_gate as gate
import pytest
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey


def fixture(nonce="9" * 64):
    owner = Ed25519PrivateKey.generate()
    observer = Ed25519PrivateKey.generate()
    now = datetime.now(UTC)
    d = dict(
        kind="hookstride-owner-local-publication-v1",
        source_revision="1" * 40,
        control_revision="2" * 40,
        reviewed_tool_sha256="3" * 64,
        historical_receipt_sha256=oa.HISTORIC,
        recipe_sha256=oa.RECIPE,
        manifest="sha256:" + "4" * 64,
        config="sha256:" + "5" * 64,
        base_manifest=gate.SERVING_MANIFEST,
        base_config="sha256:e93c973377c3d9dd0a0ec1838a0081b60ec4db7b657ba04647073381d5468626",
        ordered_layers=["sha256:" + x * 64 for x in "678"],
        roundtrip_evidence_sha256="7" * 64,
        issued_at=now.isoformat(),
        package=oa.PACKAGE,
        control_repository=oa.CONTROL,
    )
    psig = owner.sign(b"Hookstride owner-local publication evidence v1\x00" + oa.canonical(d))
    a = dict(
        kind="owner-local-rehearsal-authorization-v1",
        nonce=nonce,
        owner_document_sha256=gate.sha(oa.canonical(d)),
        issued_at=now.isoformat(),
    )
    expected = dict(
        source_revision=d["source_revision"],
        control_revision=d["control_revision"],
        desired_runtime_sha256="a" * 64,
        host_pin_sha256="b" * 64,
        historical_observation_sha256="c" * 64,
        acl_observation_sha256="d" * 64,
    )
    obs = dict(
        kind="independent-owner-local-rehearsal-observation-v1",
        nonce=a["nonce"],
        owner_document_sha256=a["owner_document_sha256"],
        observed_publication=d.copy(),
        serving_revision=gate.SERVING_REVISION,
        serving_manifest=gate.SERVING_MANIFEST,
        serving_diff_ids_sha256=gate.DIFF_IDS,
        anonymous_denied=True,
        issued_at=now.isoformat(),
        **expected,
    )
    opub = owner.public_key().public_bytes_raw()
    vpub = observer.public_key().public_bytes_raw()
    return dict(
        authorization=oa.canonical(a),
        authorization_sig=owner.sign(gate.OWNER_DOMAIN + oa.canonical(a)),
        owner_document=oa.canonical(d),
        publication_sig=psig,
        observation=oa.canonical(obs),
        observation_sig=observer.sign(gate.OBSERVER_DOMAIN + oa.canonical(obs)),
        owner_key=opub,
        owner_pin=hashlib.sha256(opub).hexdigest(),
        observer_key=vpub,
        observer_pin=hashlib.sha256(vpub).hexdigest(),
        trusted_challenge=a["nonce"],
        trusted_expected=expected,
        now=now,
    )


def test_concurrent_and_durable_replay(tmp_path):
    path = tmp_path / "review.sqlite"
    args = fixture()
    os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))

    def consume():
        with sqlite3.connect(path) as db:
            try:
                result = gate.consume_review_evidence(db, **args)
            except sqlite3.IntegrityError:
                return "replay"
            assert result["deployment_authorized"] is False
            return "consumed"

    with ThreadPoolExecutor(max_workers=2) as executor:
        assert sorted(executor.map(lambda _: consume(), range(2))) == ["consumed", "replay"]
    assert consume() == "replay"
    # Fresh signed challenge, same immutable manifest is still a replay.
    with sqlite3.connect(path) as db, pytest.raises(sqlite3.IntegrityError):
        gate.consume_review_evidence(db, **fixture(nonce="8" * 64))


@pytest.mark.parametrize("change", ["stale", "observer", "nonce", "pin", "expected", "signature"])
def test_invalid_evidence_never_consumed(change):
    a = fixture()
    if change == "stale":
        a["now"] += timedelta(minutes=16)
    elif change == "observer":
        a["observer_pin"] = a["owner_pin"]
    elif change == "nonce":
        a["trusted_challenge"] = "0" * 64
    elif change == "pin":
        a["owner_pin"] = "0" * 64
    elif change == "expected":
        a["trusted_expected"]["host_pin_sha256"] = "0" * 64
    else:
        a["observation_sig"] = bytes(64)
    with sqlite3.connect(":memory:") as db:
        with pytest.raises((ValueError, InvalidSignature)):
            gate.consume_review_evidence(db, **a)
        assert db.execute("SELECT count(*) FROM sqlite_master").fetchone() == (0,)


@pytest.mark.parametrize(
    "raw",
    [
        b'{"same":"a","same":"b"}',
        b"[]",
        b"x" * (64 * 1024 + 1),
        b'{"v":NaN}',
        b'{"v":Infinity}',
        b'{"v":-Infinity}',
        b'{"v":1e999}',
        b'{"v":' + b"[" * 13 + b'"a"' + b"]" * 13 + b"}",
        b'{ "v": "x" }',
    ],
)
def test_strict_input(raw):
    with pytest.raises(ValueError):
        gate.parse(raw)


@pytest.mark.parametrize(
    "bad", ["raw-dict", "memory", "unsafe-sync", "unsafe-journal", "public-file"]
)
def test_boundary_and_storage_refuse(tmp_path, bad):
    args = fixture()
    path = tmp_path / "review.sqlite"
    os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    with sqlite3.connect(":memory:" if bad == "memory" else path) as db:
        if bad == "raw-dict":
            args["authorization"] = gate.parse(args["authorization"])
        elif bad == "unsafe-sync":
            db.execute("PRAGMA synchronous=OFF")
        elif bad == "unsafe-journal":
            db.execute("PRAGMA journal_mode=OFF")
        elif bad == "public-file":
            path.chmod(0o644)
        with pytest.raises(ValueError):
            gate.consume_review_evidence(db, **args)
        assert db.execute("SELECT count(*) FROM sqlite_master").fetchone() == (0,)


@pytest.mark.parametrize("kind", ["weak-table", "trigger", "public-parent"])
def test_existing_ledger_schema_and_parent_refused(tmp_path, kind):
    path = tmp_path / "review.sqlite"
    os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    with sqlite3.connect(path) as db:
        if kind == "weak-table":
            db.execute(
                "CREATE TABLE owner_rehearsal_consumption (nonce TEXT, manifest TEXT, "
                "observation_sha256 TEXT, consumed_at TEXT)"
            )
        elif kind == "trigger":
            db.execute(gate.LEDGER_SCHEMA)
            db.execute(
                "CREATE TRIGGER discard AFTER INSERT ON owner_rehearsal_consumption "
                "BEGIN DELETE FROM owner_rehearsal_consumption; END"
            )
        else:
            tmp_path.chmod(0o755)
        db.commit()
        with pytest.raises(ValueError):
            gate.consume_review_evidence(db, **fixture())
        if kind != "public-parent":
            assert db.execute("SELECT count(*) FROM owner_rehearsal_consumption").fetchone() == (0,)
