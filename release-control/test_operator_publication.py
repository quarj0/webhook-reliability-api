"""Synthetic owner/observer keys, mock package I/O and local journal only."""

import json
import sqlite3
import subprocess
from pathlib import Path

import observe_private_registry as registry
import operator_signing as signing
import owner_publication_writer as writer
import pytest
import retained_bridge_release as plan
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from prepare_retained_publication_launcher import writer_check, writer_launcher

ROOT = Path(__file__).resolve().parent
SOURCE = "25f6d0bb22737de1e80a4734d886847d7d3a0076"
TAG = "owner-bridge-1798282828-123456789012345678901234"
DIGEST = "sha256:" + "1" * 64


def test_real_synthetic_local_key_signature(tmp_path):
    ident = signing.enroll_local_key(tmp_path, "owner")
    assert len(ident["sha256_fingerprint"]) == 64
    key = tmp_path / "owner.pem"
    assert key.stat().st_mode & 0o777 == 0o600
    assert signing.DOMAINS["owner"][0] == plan.OWNER_DOMAIN
    raw = signing.canonical({"kind": signing.DOMAINS["owner"][1]})
    signature = signing.sign_local_document(key, "owner", raw)
    Ed25519PublicKey.from_public_bytes(bytes.fromhex(ident["ed25519_public_key_hex"])).verify(
        signature, plan.OWNER_DOMAIN + raw
    )
    with pytest.raises(ValueError):
        signing.enroll_local_key(tmp_path, "owner")
    key.chmod(0o644)
    with pytest.raises(ValueError):
        signing.sign_local_document(key, "owner", raw)


def test_paginated_package_metadata():
    records = [{"id": 1}, {"id": 2}]
    assert (
        registry.pages(json.dumps(records[:1]).encode() + b"\n" + json.dumps(records[1:]).encode())
        == records
    )
    for raw in (b"", b"[]\n{}", b'[{"id":1,"id":2}]', b"[]\nnot-json"):
        with pytest.raises(ValueError):
            registry.pages(raw)


@pytest.mark.parametrize("status", ["401", "403", "200", "404"])
def test_anonymous_status_fail_closed(monkeypatch, status):
    def fake(args):
        assert args[:2] == ["curl", "-q"]
        if "--get" in args and status == "200":
            Path(args[args.index("--output") + 1]).write_text('{"token":"anonymous-fixture"}')
        return status.encode()

    monkeypatch.setattr(registry, "run", fake)
    if status in {"401", "403"}:
        assert registry.deny_anonymous(registry.MARKER)
    else:
        with pytest.raises(ValueError):
            registry.deny_anonymous(registry.MARKER)


def test_writer_launcher_order():
    launcher = writer_launcher((ROOT / "start_isolated_rehearsal.sh").read_bytes())
    check = writer_check(
        (ROOT.parent / ".github/workflows/release2-legacy-bridge-publication.yml").read_bytes(),
        SOURCE,
        "/run/user/1000/hookstride-bridge-AbCdEfGh",
        "/home/quarjo/.config/hookstride-release/plan12345",
        "/tmp/archive123",
        "/home/quarjo/webhook-reliability-api/.venv/bin/python",
    )
    for shell in (launcher, check):
        subprocess.run(["bash", "-n"], input=shell, text=True, check=True)
        assert "docker push" not in shell and "docker build --network" not in shell
    assert "owner-reviewed-exclusive-registry-publication-only" in launcher
    assert check.index("Exact historical image or bridge proof did not match") < check.index(
        "owner_publication_writer.py"
    )


@pytest.mark.parametrize("failure", ["none", "push", "post"])
def test_writer_mock_once_and_uncertain_never_retry(tmp_path, monkeypatch, failure):
    before = {
        "versions": [
            {"id": 1, "name": plan.PARTIAL_DIGEST, "tags": []},
            {"id": 2, "name": plan.MARKER_DIGEST, "tags": [plan.MARKER]},
        ]
    }
    after = {"versions": before["versions"] + [{"id": 3, "name": DIGEST, "tags": [TAG]}]}
    calls = []

    def observe(_actor, count, _marker):
        if count == 3 and failure == "post":
            raise ValueError("synthetic denials")
        return {"inventory": before if count == 2 else after}

    def run(args, timeout=90):
        calls.append(args)
        if args[:2] == ["docker", "push"]:
            if failure == "push":
                raise subprocess.CalledProcessError(1, args)
            return f"{TAG}: digest: {DIGEST} size: 123\n".encode()
        return b""

    monkeypatch.setattr(writer, "refs", lambda _: None)
    monkeypatch.setattr(writer, "check_daemon", lambda: ["synthetic-layer"])
    monkeypatch.setattr(writer, "observe", observe)
    monkeypatch.setattr(
        writer,
        "load_plan",
        lambda *_: (
            {"config": writer.CONFIG, "package": writer.PACKAGE, "new_tag": TAG},
            "a" * 64,
        ),
    )
    monkeypatch.setattr(writer, "owner_confirm", lambda _: None)
    monkeypatch.setattr(writer, "run", run)
    monkeypatch.setattr(writer, "verify_roundtrip", lambda *_: {"deployment_authorized": False})
    if failure == "none":
        receipt = writer.publish(tmp_path, SOURCE)
        assert receipt["manifest"] == DIGEST and receipt["deployment_authorized"] is False
    else:
        with pytest.raises((ValueError, subprocess.CalledProcessError)):
            writer.publish(tmp_path, SOURCE)
    with sqlite3.connect(tmp_path / "publication-reservations.sqlite") as db:
        actual = db.execute("SELECT published_digest FROM publication_reservations").fetchone()[0]
        assert actual == (DIGEST if failure == "none" else None)
    with pytest.raises((sqlite3.IntegrityError, ValueError)):
        writer.publish(tmp_path, SOURCE)
    assert sum(c[:2] == ["docker", "push"] for c in calls) == 1


def test_independent_read_only_generated_proof():
    import prepare_independent_registry_observer as independent

    launcher = independent.launcher((ROOT / "start_isolated_rehearsal.sh").read_bytes())
    generated = independent.generate(
        (ROOT.parent / ".github/workflows/release2-legacy-bridge-publication.yml").read_bytes(),
        SOURCE,
        "/run/user/1000/hookstride-bridge-AbCdEfGh",
        "/home/observer/.cache/hookstride-bridge-data-AbCdEfGh",
        "observer-account",
        DIGEST,
        TAG,
        "/tmp/archive123",
    )
    for shell in (launcher, generated):
        subprocess.run(["bash", "-n"], input=shell, text=True, check=True)
        assert "docker push" not in shell and "docker build --network" not in shell
    assert "independent-read-only-registry-context-owner-approved" in launcher
    assert "docker login ghcr.io --username observer-account" in generated
    assert writer.CONFIG in generated
    assert "Exact historical image or bridge proof did not match" in generated
    assert "independent_registry_observation.py" in generated


def test_canonical_document_composer():
    import hashlib
    from datetime import UTC, datetime

    import compose_publication_documents as composer
    import test_retained_bridge_release as fixtures
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    args = fixtures.fixture()
    observer_doc = plan.parse(args["observer_raw"])
    host = observer_doc["host_observation"]
    key = Ed25519PrivateKey.generate()
    pub = key.public_key().public_bytes_raw()
    sig = key.sign(composer.HOST_DOMAIN + signing.canonical(host["evidence"]))
    doc = composer.observer_document(
        host,
        sig,
        pub,
        hashlib.sha256(pub).hexdigest(),
        SOURCE,
        args["trusted_host_pin"],
        {"inventory": args["trusted_inventory"], "anonymous_denied": True, "acl_verified": False},
        datetime.now(UTC),
    )
    assert doc["host_observation"] == host and doc["private_acl_reviewed"] is True
    with pytest.raises(InvalidSignature):
        composer.observer_document(
            host,
            bytes(64),
            pub,
            hashlib.sha256(pub).hexdigest(),
            SOURCE,
            args["trusted_host_pin"],
            {
                "inventory": args["trusted_inventory"],
                "anonymous_denied": True,
                "acl_verified": False,
            },
            datetime.now(UTC),
        )
