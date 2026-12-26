"""Only synthetic signatures, metadata and generated shell checks."""

import hashlib
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import retained_bridge_release as r
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from owner_attestation import canonical
from prepare_retained_bridge_check import (
    CONFIG,
    DATA,
    PRIOR_RUNTIME,
    generate_check,
    generate_launcher,
)

ROOT = Path(__file__).resolve().parent
SOURCE = "25f6d0bb22737de1e80a4734d886847d7d3a0076"
RUNTIME = "/run/user/1000/hookstride-bridge-AbCdEfGh"


def test_retained_reverification_only():
    launcher = generate_launcher((ROOT / "start_isolated_rehearsal.sh").read_bytes())
    check = generate_check(
        (ROOT.parent / ".github/workflows/release2-legacy-bridge-publication.yml").read_bytes(),
        SOURCE,
        RUNTIME,
    )
    for script in (launcher, check):
        subprocess.run(["bash", "-n"], input=script, text=True, check=True)
        assert "docker push" not in script and "docker build --network" not in script
    assert DATA in launcher and PRIOR_RUNTIME in launcher
    assert (
        "flock -n 9" in launcher
        and 'test "$3" = owner-confirmed-isolated-store-exclusive' in launcher
    )
    assert CONFIG in check and "Exact historical image or bridge proof did not match" in check
    assert (
        "docker image save" in check
        and "docker run --rm --pull=never --network=none --read-only" in check
    )
    assert "verify-retained-bridge-only" in check


def fixture(native_change=None):
    now = datetime.now(UTC)
    owner, observer = Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()
    host_key = Ed25519PrivateKey.generate()
    key1, key2 = owner.public_key().public_bytes_raw(), observer.public_key().public_bytes_raw()
    key3 = host_key.public_key().public_bytes_raw()
    inventory = {
        "package": r.PACKAGE,
        "visibility": "private",
        "repository": r.CONTROL,
        "versions": [
            {"id": r.PARTIAL_ID, "name": r.PARTIAL_DIGEST, "tags": []},
            {"id": 1847611226, "name": r.MARKER_DIGEST, "tags": [r.MARKER]},
        ],
    }
    host = {
        "kind": "trusted-host-historical-serving-observation-review-only",
        "deployment_authorized": False,
        "reviewed_source_revision": SOURCE,
        "historical": {
            "kind": "historical-receipt-audit-only",
            "deployment_authorized": False,
            "revision": r.LEGACY,
            "run_id": 49189382812,
            "run_attempt": 1,
            "job_id": 151323146947,
            "image": r.IMAGE,
            "receipt_sha256": r.HISTORIC,
        },
        "serving": {
            "host_pin_sha256": "a" * 64,
            "route_sha256": "b" * 64,
            "serving_slot": "hookstride-prod-private-api-4552257",
            "serving_container_id": "c" * 64,
            "serving_revision": r.LEGACY,
            "serving_manifest": r.MANIFEST,
            "serving_diff_ids_sha256": r.DIFF_IDS,
            "serving_driver_type": "io.containerd.snapshotter.v1",
            "origin_and_public_health": True,
        },
        "observed_at": now.isoformat(),
    }
    obs = {
        "kind": "retained-bridge-publication-observer-v1",
        "source_revision": SOURCE,
        "control_revision": r.CONTROL_REV,
        "config": r.CONFIG,
        "host_observation": {"evidence": host, "evidence_sha256": r.sha(canonical(host) + b"\n")},
        "host_signature_hex": host_key.sign(r.HOST_DOMAIN + canonical(host)).hex(),
        "host_key_pin": hashlib.sha256(key3).hexdigest(),
        "observer_actor": "independent-reader",
        "native_verification": None,
        "nonce": "d" * 64,
        "publication_enrollment_sha256": "e" * 64,
        "inventory_sha256": r.sha(canonical(inventory)),
        "anonymous_denied": True,
        "private_acl_reviewed": True,
        "issued_at": now.isoformat(),
    }
    native_pins = None
    control = r.CONTROL_REV
    actor = "independent-reader"
    if native_change is not None:
        from native_private_observer import WORKFLOW

        control = "f" * 40
        actor = r.NATIVE_IDENTITY
        native_pins = {
            "repository_id": 12,
            "workflow_id": 34,
            "workflow_sha256": "9" * 64,
            "tools_revision": "a" * 40,
        }
        evidence = {
            "schema_version": 1,
            "kind": "private-bridge-native-observation-v1",
            "repository": r.CONTROL,
            "control_revision": control,
            "source_revision": SOURCE,
            "tools_revision": native_pins["tools_revision"],
            "workflow": WORKFLOW,
            "run_id": 56,
            "run_attempt": 1,
            "mode": "metadata",
            "inventory": inventory,
            "anonymous_denied": True,
            "acl_reviewed": False,
            "observed_at": now.isoformat(),
            "bridge_proof": None,
            "deployment_authorized": False,
        }
        receipt = {
            "kind": "authenticated-native-private-observer-verification-v1",
            "repository": r.CONTROL,
            "repository_id": 12,
            "workflow": WORKFLOW,
            "workflow_id": 34,
            "workflow_sha256": native_pins["workflow_sha256"],
            "run_id": 56,
            "run_attempt": 1,
            "job_id": 78,
            "artifact_id": 90,
            "artifact_sha256": "sha256:" + "b" * 64,
            "job_log_sha256": "c" * 64,
            "evidence_sha256": r.sha(canonical(evidence)),
            "verified_evidence": evidence,
            "authenticated_reader": "quarj0",
            "native_observer_identity": actor,
            "verified_at": now.isoformat(),
            "manual_acl_review_required": True,
            "independent_local_signature_required": True,
            "publication_authorized": False,
            "deployment_authorized": False,
        }
        if native_change == "wrong-workflow":
            receipt["workflow_id"] = 35
        elif native_change == "fake-digest":
            receipt["evidence_sha256"] = "0" * 64
        elif native_change == "wrong-actor":
            receipt["native_observer_identity"] = "quarj0"
        elif native_change == "old-control":
            control = r.CONTROL_REV
        elif native_change == "wrong-tools":
            evidence["tools_revision"] = "b" * 40
            receipt["evidence_sha256"] = r.sha(canonical(evidence))
        elif native_change == "stale":
            evidence["observed_at"] = (now - timedelta(minutes=16)).isoformat()
            receipt["evidence_sha256"] = r.sha(canonical(evidence))
        elif native_change == "fake-authority":
            receipt["publication_authorized"] = True
        obs.update(control_revision=control, observer_actor=actor, native_verification=receipt)
    auth = {
        "kind": "retained-bridge-publication-owner-review-v1",
        "nonce": "d" * 64,
        "source_revision": SOURCE,
        "control_revision": r.CONTROL_REV,
        "config": r.CONFIG,
        "package": r.PACKAGE,
        "new_tag": "owner-bridge-1798282828-123456789012345678901234",
        "observer_sha256": r.sha(canonical(obs)),
        "publication_enrollment_sha256": "e" * 64,
        "issued_at": now.isoformat(),
    }
    auth["control_revision"] = control
    return dict(
        owner_raw=canonical(auth),
        owner_signature=owner.sign(r.OWNER_DOMAIN + canonical(auth)),
        observer_raw=canonical(obs),
        observer_signature=observer.sign(r.OBSERVER_DOMAIN + canonical(obs)),
        owner_key=key1,
        owner_pin=hashlib.sha256(key1).hexdigest(),
        observer_key=key2,
        observer_pin=hashlib.sha256(key2).hexdigest(),
        host_key=key3,
        host_key_pin=hashlib.sha256(key3).hexdigest(),
        trusted_observer_actor=actor,
        trusted_control_revision=control,
        trusted_native_observer=native_pins,
        trusted_enrollment_sha256="e" * 64,
        trusted_source=SOURCE,
        trusted_host_pin="a" * 64,
        trusted_inventory=inventory,
        trusted_challenge="d" * 64,
        now=now,
    )


@pytest.mark.parametrize(
    "change",
    [
        "none",
        "wrong-host",
        "stale",
        "source",
        "inventory",
        "signature",
        "nonce",
        "raw",
        "host-key",
        "duplicate-key",
        "actor",
        "anchor",
        "stripped-host",
    ],
)
def test_dual_signature_review_only(change):
    args = fixture()
    if change == "wrong-host":
        args["trusted_host_pin"] = "0" * 64
    elif change == "stale":
        args["now"] += timedelta(minutes=16)
    elif change == "source":
        args["trusted_source"] = "0" * 40
    elif change == "inventory":
        args["trusted_inventory"]["versions"][0]["tags"] = ["unapproved"]
    elif change == "signature":
        args["owner_signature"] = bytes(64)
    elif change == "nonce":
        args["trusted_challenge"] = "0" * 64
    elif change == "raw":
        args["owner_raw"] = b'{"v":NaN}'
    elif change == "host-key":
        args["host_key"] = Ed25519PrivateKey.generate().public_key().public_bytes_raw()
    elif change == "duplicate-key":
        args["host_key"] = args["owner_key"]
        args["host_key_pin"] = args["owner_pin"]
    elif change == "actor":
        args["trusted_observer_actor"] = "quarj0"
    elif change == "anchor":
        args["trusted_enrollment_sha256"] = "0" * 64
    elif change == "stripped-host":
        doc = r.parse(args["observer_raw"])
        del doc["host_signature_hex"]
        args["observer_raw"] = canonical(doc)
    if change == "none":
        plan = r.review_publication_plan(**args)
        assert plan["publication_authorized"] is False and plan["deployment_authorized"] is False
        assert plan["config"] == CONFIG
    else:
        with pytest.raises((ValueError, InvalidSignature)):
            r.review_publication_plan(**args)


@pytest.mark.parametrize(
    "change",
    [
        "none",
        "wrong-workflow",
        "fake-digest",
        "wrong-actor",
        "old-control",
        "wrong-tools",
        "stale",
        "fake-authority",
    ],
)
def test_native_receipt_signed_against_enrolled_pins(change):
    args = fixture(change)
    if change == "none":
        receipt = r.review_publication_plan(**args)
        assert receipt["publication_authorized"] is False
    else:
        with pytest.raises(ValueError):
            r.review_publication_plan(**args)


def test_native_metadata_export_launcher():
    from prepare_retained_publication_launcher import metadata_check, metadata_launcher

    launcher = metadata_launcher((ROOT / "start_isolated_rehearsal.sh").read_bytes())
    check = metadata_check(
        (ROOT.parent / ".github/workflows/release2-legacy-bridge-publication.yml").read_bytes(),
        SOURCE,
        RUNTIME,
        "/home/quarjo/.config/hookstride-release/metadata01",
        "/tmp/review-archive",
        "/home/quarjo/.venv/bin/python",
    )
    for script in (launcher, check):
        subprocess.run(["bash", "-n"], input=script, text=True, check=True)
        assert "docker push" not in script and "owner_publication_writer.py" not in script
    assert "--metadata-export" in launcher
    assert "export_private_base_metadata.py" in check
    assert "verify-retained-bridge-only" in check


@pytest.mark.parametrize("change", ["none", "forged-run", "changed-log", "wrong-artifact", "stale"])
def test_writer_rechecks_actual_native_evidence(monkeypatch, change):
    import copy

    import native_private_observer
    import owner_publication_writer as writer

    args = fixture("none")
    signed = r.parse(args["observer_raw"])["native_verification"]
    actual = copy.deepcopy(signed)
    if change == "forged-run":
        actual["run_id"] += 1
    elif change == "changed-log":
        actual["job_log_sha256"] = "0" * 64
    elif change == "wrong-artifact":
        actual["artifact_id"] += 1
    elif change == "stale":
        actual["verified_at"] = (args["now"] - timedelta(minutes=16)).isoformat()
    pins = {
        "native_observer": args["trusted_native_observer"],
        "control_revision": args["trusted_control_revision"],
        "trusted_source": args["trusted_source"],
    }
    calls = []

    def verify(github, **kwargs):
        calls.append(kwargs)
        assert kwargs["run"] == signed["run_id"] and kwargs["artifact"] == signed["artifact_id"]
        return actual

    monkeypatch.setattr(native_private_observer, "verify", verify)
    if change == "none":
        writer.recheck_native_observer(signed, pins, args["trusted_inventory"], object())
    else:
        with pytest.raises(ValueError):
            writer.recheck_native_observer(signed, pins, args["trusted_inventory"], object())
    assert len(calls) == 1


@pytest.mark.parametrize("changed", [False, True])
def test_native_writer_load_plan_cannot_bypass_recheck(tmp_path, monkeypatch, changed):
    import copy

    import native_private_observer
    import owner_publication_writer as writer

    args = fixture("none")
    names = ["owner_raw", "observer_raw", "owner_signature", "observer_signature"]
    files = ["owner.json", "observer.json", "owner.signature", "observer.signature"]
    for name, path in zip(names, files, strict=True):
        output = tmp_path / path
        output.write_bytes(args[name])
        output.chmod(0o600)
    pins = {
        k: args[k]
        for k in ("owner_pin", "observer_pin", "host_key_pin", "trusted_source", "trusted_host_pin")
    }
    pins.update({k + "_hex": args[k].hex() for k in ("owner_key", "observer_key", "host_key")})
    pins.update(
        observer_actor=args["trusted_observer_actor"],
        control_revision=args["trusted_control_revision"],
        native_observer=args["trusted_native_observer"],
    )
    signed = r.parse(args["observer_raw"])["native_verification"]
    receipt = copy.deepcopy(signed)
    if changed:
        receipt["artifact_sha256"] = "sha256:" + "0" * 64
    calls = []
    monkeypatch.setattr(
        native_private_observer, "verify", lambda *a, **kw: calls.append(kw) or receipt
    )
    monkeypatch.setattr(writer, "refs", lambda *a: None)
    monkeypatch.setattr(writer, "observe", lambda *a: {"inventory": args["trusted_inventory"]})
    if changed:
        with pytest.raises(ValueError):
            writer.load_plan(
                tmp_path,
                args["trusted_inventory"],
                SOURCE,
                args["now"],
                pins,
                args["trusted_enrollment_sha256"],
            )
    else:
        result, nonce = writer.load_plan(
            tmp_path,
            args["trusted_inventory"],
            SOURCE,
            args["now"],
            pins,
            args["trusted_enrollment_sha256"],
        )
        assert result["publication_authorized"] is False and nonce == args["trusted_challenge"]
    assert len(calls) == 1
