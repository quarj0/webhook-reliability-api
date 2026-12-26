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
    assert "docker image save" in check and "docker run --rm --network=none --read-only" in check
    assert "verify-retained-bridge-only" in check


def fixture():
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
            {"id": 12345, "name": r.MARKER_DIGEST, "tags": [r.MARKER]},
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
        "nonce": "d" * 64,
        "publication_enrollment_sha256": "e" * 64,
        "inventory_sha256": r.sha(canonical(inventory)),
        "anonymous_denied": True,
        "private_acl_reviewed": True,
        "issued_at": now.isoformat(),
    }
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
        trusted_observer_actor="independent-reader",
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
