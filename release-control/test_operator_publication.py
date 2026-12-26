"""Synthetic owner/observer keys, mock package I/O and local journal only."""

import json
import sqlite3
import subprocess
from pathlib import Path

import global_publication_journal as journal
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


def setup_authority(tmp_path, monkeypatch):
    from test_retained_bridge_release import fixture

    args = fixture()
    path = tmp_path / "authority"
    path.mkdir(mode=0o700)
    monkeypatch.setattr(journal, "AUTHORITY", path)
    pins = {
        "owner_key_hex": args["owner_key"].hex(),
        "owner_pin": args["owner_pin"],
        "observer_key_hex": args["observer_key"].hex(),
        "observer_pin": args["observer_pin"],
        "host_key_hex": args["host_key"].hex(),
        "host_key_pin": args["host_key_pin"],
        "trusted_source": SOURCE,
        "trusted_host_pin": args["trusted_host_pin"],
        "observer_actor": "independent-reader",
        "native_observer": None,
        "control_revision": plan.CONTROL_REV,
        "config": writer.CONFIG,
    }
    anchor = journal.enroll(pins)
    challenge = journal.issue_challenge(args["now"])
    return path, anchor, challenge["challenge"]


@pytest.mark.parametrize("failure", ["none", "before-push", "push", "post"])
def test_writer_mock_once_and_uncertain_never_retry(tmp_path, monkeypatch, failure):
    authority, anchor, nonce = setup_authority(tmp_path, monkeypatch)
    plan1 = tmp_path / "plan1"
    plan2 = tmp_path / "plan2"
    plan1.mkdir(mode=0o700)
    plan2.mkdir(mode=0o700)
    before = {
        "versions": [
            {"id": 1, "name": plan.PARTIAL_DIGEST, "tags": []},
            {"id": 2, "name": plan.MARKER_DIGEST, "tags": [plan.MARKER]},
        ]
    }
    after = {"versions": before["versions"] + [{"id": 3, "name": DIGEST, "tags": [TAG]}]}
    calls = []
    proof_calls = []

    def observe(_actor, count, _marker):
        if count == 3 and failure == "post":
            raise ValueError("synthetic denials")
        return {"inventory": before if count == 2 else after}

    def run(args, timeout=90):
        calls.append(args)
        if args[:2] == ["docker", "tag"] and failure == "before-push":
            raise subprocess.CalledProcessError(1, args)
        if args[:2] == ["docker", "push"]:
            if failure == "push":
                raise subprocess.CalledProcessError(1, args)
            return f"{TAG}: digest: {DIGEST} size: 123\n".encode()
        return b""

    monkeypatch.setattr(writer, "verify_retained_lock", lambda: None)
    monkeypatch.setattr(writer, "reverify_retained_proof", lambda _: proof_calls.append(True))
    monkeypatch.setattr(writer, "refs", lambda *_: None)
    monkeypatch.setattr(writer, "check_daemon", lambda: ["synthetic-layer"])
    monkeypatch.setattr(writer, "observe", observe)
    monkeypatch.setattr(
        writer,
        "load_plan",
        lambda *_: (
            {
                "config": writer.CONFIG,
                "package": writer.PACKAGE,
                "new_tag": TAG,
                "publication_enrollment_sha256": anchor,
            },
            nonce,
        ),
    )
    monkeypatch.setattr(writer, "owner_confirm", lambda _: None)
    monkeypatch.setattr(writer, "run", run)
    monkeypatch.setattr(writer, "verify_roundtrip", lambda *_: {"deployment_authorized": False})
    if failure == "none":
        receipt = writer.publish(plan1, SOURCE)
        assert receipt["manifest"] == DIGEST and receipt["deployment_authorized"] is False
    else:
        with pytest.raises((ValueError, subprocess.CalledProcessError)):
            writer.publish(plan1, SOURCE)
    with sqlite3.connect(authority / journal.LEDGER_NAME) as db:
        actual = db.execute("SELECT published_digest FROM publication_reservations").fetchone()[0]
        assert actual == (DIGEST if failure == "none" else None)
    with pytest.raises((sqlite3.IntegrityError, ValueError)):
        writer.publish(plan2, SOURCE)
    # Fresh globally-issued challenge and changed tag still cannot reuse config.
    from datetime import UTC, datetime

    nonce2 = journal.issue_challenge(datetime.now(UTC))["challenge"]
    monkeypatch.setattr(
        writer,
        "load_plan",
        lambda *_: (
            {
                "config": writer.CONFIG,
                "package": writer.PACKAGE,
                "new_tag": TAG + "1",
                "publication_enrollment_sha256": anchor,
            },
            nonce2,
        ),
    )
    with pytest.raises((sqlite3.IntegrityError, ValueError)):
        writer.publish(plan2, SOURCE)
    assert sum(c[:2] == ["docker", "push"] for c in calls) == (0 if failure == "before-push" else 1)
    assert proof_calls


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
        {
            "inventory": args["trusted_inventory"],
            "actor": "independent-reader",
            "anonymous_denied": True,
            "acl_verified": False,
        },
        datetime.now(UTC),
        "independent-reader",
        args["trusted_challenge"],
        args["trusted_enrollment_sha256"],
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
                "actor": "independent-reader",
                "anonymous_denied": True,
                "acl_verified": False,
            },
            datetime.now(UTC),
            "independent-reader",
            args["trusted_challenge"],
            args["trusted_enrollment_sha256"],
        )


def test_global_journal_missing_replaced_and_hardlink(tmp_path, monkeypatch):
    import os

    path = tmp_path / "authority"
    path.mkdir(mode=0o700)
    monkeypatch.setattr(journal, "AUTHORITY", path)
    with pytest.raises((ValueError, OSError)), journal.open_enrolled():
        pass
    assert not list(path.iterdir())
    # Set up an actual synthetic enrolled journal at a second fixture path.
    parent = tmp_path / "fixture"
    parent.mkdir(mode=0o700)
    authority, _, _ = setup_authority(parent, monkeypatch)
    ledger = authority / journal.LEDGER_NAME
    extra = authority / "hardlink"
    os.link(ledger, extra)
    with pytest.raises(ValueError), journal.open_enrolled():
        pass
    extra.unlink()
    replacement = authority / "copy"
    replacement.write_bytes(ledger.read_bytes())
    replacement.chmod(0o600)
    os.replace(replacement, ledger)
    with pytest.raises(ValueError), journal.open_enrolled():
        pass


def test_global_concurrency_rejects_second_authority_open(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    authority, _, _ = setup_authority(tmp_path, monkeypatch)
    entered = Event()
    release = Event()

    def first():
        with journal.open_enrolled():
            entered.set()
            assert release.wait(5)

    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(first)
        assert entered.wait(5)
        try:
            with pytest.raises(BlockingIOError), journal.open_enrolled():
                pass
        finally:
            release.set()
        future.result()


def test_plan_cannot_override_enrolled_trust(tmp_path):
    (tmp_path / "trust.json").write_text('{"owner_key_hex":"forged"}')
    with pytest.raises(ValueError):
        writer.load_plan(tmp_path, {}, SOURCE, None, {}, "a" * 64)


@pytest.mark.parametrize("mode", ["absent", "wrong", "valid"])
def test_actual_fd_lock_rejects_forged_environment(tmp_path, mode):
    import sys

    expected = tmp_path / "expected"
    expected.mkdir(mode=0o700)
    wrong = tmp_path / "wrong"
    wrong.mkdir(mode=0o700)
    code = """import os, sys
import owner_publication_writer as w
w.DATA = sys.argv[1]
mode = sys.argv[2]
if mode != "absent":
    fd = os.open(sys.argv[1] if mode == "valid" else sys.argv[3], os.O_RDONLY | os.O_DIRECTORY)
    os.dup2(fd, 9)
w.verify_retained_lock()
"""
    result = subprocess.run(
        [sys.executable, "-B", "-c", code, str(expected), mode, str(wrong)],
        env={
            "PATH": str(Path(sys.executable).parent) + ":/usr/bin:/bin",
            "PYTHONPATH": str(ROOT),
            "DOCKER_HOST": "unix:///run/user/1000/hookstride-bridge-FAKEfake/docker.sock",
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert (result.returncode == 0) == (mode == "valid"), result.stderr


def test_direct_writer_requires_full_retained_reproof(tmp_path, monkeypatch):
    authority, anchor, nonce = setup_authority(tmp_path, monkeypatch)
    plan_dir = tmp_path / "plan"
    plan_dir.mkdir(mode=0o700)
    calls = []
    monkeypatch.setattr(writer, "verify_retained_lock", lambda: None)
    monkeypatch.setattr(writer, "refs", lambda *_: None)
    monkeypatch.setattr(writer, "check_daemon", lambda: [])
    monkeypatch.setattr(writer, "observe", lambda *_: {"inventory": {}})
    monkeypatch.setattr(
        writer,
        "load_plan",
        lambda *_: (
            {
                "config": writer.CONFIG,
                "package": writer.PACKAGE,
                "new_tag": TAG,
                "publication_enrollment_sha256": anchor,
            },
            nonce,
        ),
    )

    def failed(_):
        raise ValueError("protected proof refused")

    monkeypatch.setattr(writer, "reverify_retained_proof", failed)
    monkeypatch.setattr(writer, "owner_confirm", lambda *_: calls.append("confirmed"))
    monkeypatch.setattr(writer, "run", lambda *_: calls.append("registry write"))
    with pytest.raises(ValueError):
        writer.publish(plan_dir, SOURCE)
    assert calls == []
    with sqlite3.connect(authority / journal.LEDGER_NAME) as db:
        assert db.execute("SELECT count(*) FROM publication_reservations").fetchone() == (0,)


def test_independent_actor_and_store_refusals():
    import prepare_independent_registry_observer as independent

    raw = (ROOT.parent / ".github/workflows/release2-legacy-bridge-publication.yml").read_bytes()
    common = (raw, SOURCE, "/run/user/1000/hookstride-bridge-AbCdEfGh")
    with pytest.raises(ValueError):
        independent.generate(
            *common,
            "/home/observer/.cache/hookstride-bridge-data-AbCdEfGh",
            "quarj0",
            DIGEST,
            TAG,
            "/tmp/archive",
        )
    with pytest.raises(ValueError):
        independent.generate(
            *common, writer.DATA, "independent-reader", DIGEST, TAG, "/tmp/archive"
        )


def test_global_anchor_tamper_refused(tmp_path, monkeypatch):
    authority, _, _ = setup_authority(tmp_path, monkeypatch)
    anchor = authority / journal.ANCHOR_NAME
    payload = json.loads(anchor.read_bytes())
    payload["pins"]["trusted_host_pin"] = "0" * 64
    anchor.write_bytes(signing.canonical(payload))
    with pytest.raises(ValueError), journal.open_enrolled():
        pass


@pytest.mark.parametrize(
    "changed", ["none", "private-ref", "workflow-bytes", "workflow-id", "actor"]
)
def test_native_enrollment_requires_installed_exact_workflow(changed):
    import base64
    import hashlib

    import global_publication_journal as journal
    from native_private_observer import REPO, SOURCE_REPO, WORKFLOW

    template = (
        Path(journal.__file__).parent / "templates/private-bridge-observer.yml"
    ).read_bytes()
    tools = next(
        line.split()[-1].decode() for line in template.splitlines() if b"TOOLS_SHA:" in line
    )
    source, control = "a" * 40, "b" * 40
    pins = {
        "trusted_source": source,
        "control_revision": control,
        "native_observer": {
            "repository_id": 1,
            "workflow_id": 2,
            "tools_revision": tools,
            "workflow_sha256": hashlib.sha256(template).hexdigest(),
        },
    }
    root, public = "/repos/" + REPO, "/repos/" + SOURCE_REPO

    class Fixture:
        def doc(self, path):
            if path == "/user":
                return {"login": "wrong" if changed == "actor" else "quarj0"}
            if path in (root, public):
                return {
                    "full_name": path.removeprefix("/repos/"),
                    "private": path == root,
                    "fork": False,
                    "default_branch": "main",
                    "id": 1,
                }
            if path == root + "/git/ref/heads/main":
                return {"object": {"sha": "0" * 40 if changed == "private-ref" else control}}
            if path == public + "/git/ref/heads/main":
                return {"object": {"sha": source}}
            if path == public + "/commits/" + tools:
                return {"sha": tools}
            if path == root + "/contents/" + WORKFLOW + "?ref=" + control:
                return {
                    "type": "file",
                    "path": WORKFLOW,
                    "encoding": "base64",
                    "content": base64.b64encode(
                        template + (b" " if changed == "workflow-bytes" else b"")
                    ).decode(),
                }
            assert path == root + "/actions/workflows/private-bridge-observer.yml"
            return {"path": WORKFLOW, "state": "active", "id": 3 if changed == "workflow-id" else 2}

    if changed == "none":
        journal.verify_installed_native_workflow(pins, Fixture())
    else:
        with pytest.raises(ValueError):
            journal.verify_installed_native_workflow(pins, Fixture())
