"""Pure review-only retained-image publication plan. No registry writer."""

import hashlib
import json
import re
from datetime import timedelta

from owner_attestation import canonical
from owner_rehearsal_gate import fresh, require, unique_fields, verify_signature
from prepare_retained_bridge_check import CONFIG
from trusted_host_observation import DIFF_IDS, IMAGE, LEGACY, MANIFEST

PACKAGE = "ghcr.io/quarj0/hookstride-production-django-legacy-bridge"
CONTROL = "quarj0/hookstride-private-release-control"
CONTROL_REV = "65710642f8e2821c20c8d7652a41df6fb892ccb9"
HISTORIC = "8ae4c5f1f382a887689892888721d96af7b8c301dd3cd905badbe0c19b4c5812"
MARKER = "initialize-1798282828-142006808890745652267951"
MARKER_DIGEST = "sha256:5243dac905c05c74da72a817f3f18d58a05542bbf06d5c5a569607c89b8bc8bd"
PARTIAL_ID = 1847611225
PARTIAL_DIGEST = "sha256:80a9c2aa41d1f4b8e3731fe5dcc3352b3e1d9338eeb8786247cf236474888af8"
SHA = re.compile(r"[0-9a-f]{40}")
HASH = re.compile(r"[0-9a-f]{64}")
OWNER_DOMAIN = b"Hookstride retained-bridge publication plan owner v1\x00"
OBSERVER_DOMAIN = b"Hookstride retained-bridge publication plan observer v1\x00"
HOST_DOMAIN = b"Hookstride historical serving observation v1\x00"


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _integer(text):
    require(len(text) <= 19)
    result = int(text)
    require(0 <= result < 2**63)
    return result


def _no_number(_):
    raise ValueError("Unexpected fractional/nonfinite evidence")


def parse(raw):
    require(type(raw) is bytes and 0 < len(raw) <= 64 * 1024)
    try:
        doc = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=unique_fields,
            parse_int=_integer,
            parse_float=_no_number,
            parse_constant=_no_number,
        )
    except RecursionError as exc:
        raise ValueError("Evidence nesting too deep") from exc
    require(isinstance(doc, dict))
    queue = [(doc, 0)]
    while queue:
        item, depth = queue.pop()
        require(depth <= 16)
        if isinstance(item, dict):
            queue.extend((child, depth + 1) for child in item.values())
        elif isinstance(item, list):
            queue.extend((child, depth + 1) for child in item)
    require(raw == canonical(doc))
    return doc


def verify_package_inventory(inventory):
    # Independently obtained authenticated registry metadata, normalized by
    # trusted caller. Never derive access or expected inventory from signed JSON.
    require(set(inventory) == {"package", "visibility", "repository", "versions"})
    require(
        inventory["package"] == PACKAGE
        and inventory["visibility"] == "private"
        and inventory["repository"] == CONTROL
    )
    versions = inventory["versions"]
    require(isinstance(versions, list) and len(versions) == 2)
    expected = {"id": PARTIAL_ID, "name": PARTIAL_DIGEST, "tags": []}
    require(versions.count(expected) == 1)
    marker = next(v for v in versions if v != expected)
    require(
        set(marker) == {"id", "name", "tags"}
        and type(marker["id"]) is int
        and marker["id"] > 0
        and marker["id"] != PARTIAL_ID
        and marker["name"] == MARKER_DIGEST
        and marker["tags"] == [MARKER]
    )
    return sha(canonical(inventory))


NATIVE_IDENTITY = "github-actions:" + CONTROL


def validate_observer_pins(actor, control, native):
    require(SHA.fullmatch(control))
    if actor == NATIVE_IDENTITY:
        require(control != CONTROL_REV and isinstance(native, dict))
        require(
            set(native) == {"repository_id", "workflow_id", "workflow_sha256", "tools_revision"}
        )
        require(
            all(type(native[k]) is int and native[k] > 0 for k in ("repository_id", "workflow_id"))
        )
        require(
            HASH.fullmatch(native["workflow_sha256"]) and SHA.fullmatch(native["tools_revision"])
        )
    else:
        require(native is None and control == CONTROL_REV)
        require(re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?", actor))
        require(actor.casefold() != "quarj0")


def verify_native_receipt(receipt, source, control, native, now):
    # Authenticated native verifier result must be obtained by the independent
    # observer and covered by its enrolled detached signature. The writer
    # independently validates all exact pins, evidence hash and freshness.
    from native_private_observer import WORKFLOW, utc, validate_evidence

    validate_observer_pins(NATIVE_IDENTITY, control, native)
    require(isinstance(receipt, dict))
    require(
        set(receipt)
        == {
            "kind",
            "repository",
            "repository_id",
            "workflow",
            "workflow_id",
            "workflow_sha256",
            "run_id",
            "run_attempt",
            "job_id",
            "artifact_id",
            "artifact_sha256",
            "job_log_sha256",
            "evidence_sha256",
            "verified_evidence",
            "authenticated_reader",
            "native_observer_identity",
            "verified_at",
            "manual_acl_review_required",
            "independent_local_signature_required",
            "publication_authorized",
            "deployment_authorized",
        }
    )
    require(receipt["kind"] == "authenticated-native-private-observer-verification-v1")
    require(receipt["repository"] == CONTROL and receipt["workflow"] == WORKFLOW)
    for key in ("repository_id", "workflow_id", "workflow_sha256"):
        require(receipt[key] == native[key] and type(receipt[key]) is type(native[key]))
    require(
        all(
            type(receipt[k]) is int and receipt[k] > 0
            for k in ("run_id", "run_attempt", "job_id", "artifact_id")
        )
    )
    require(re.fullmatch(r"sha256:[a-f0-9]{64}", receipt["artifact_sha256"]))
    require(HASH.fullmatch(receipt["job_log_sha256"]))
    require(
        receipt["authenticated_reader"] == "quarj0"
        and receipt["native_observer_identity"] == NATIVE_IDENTITY
    )
    require(
        receipt["manual_acl_review_required"] is True
        and receipt["independent_local_signature_required"] is True
    )
    require(
        receipt["publication_authorized"] is False and receipt["deployment_authorized"] is False
    )
    fresh(receipt["verified_at"], now, timedelta(minutes=15))
    evidence = receipt["verified_evidence"]
    raw = canonical(evidence)
    require(receipt["evidence_sha256"] == sha(raw))
    fresh(evidence["observed_at"], now, timedelta(minutes=15))
    verified_at = utc(receipt["verified_at"])
    validate_evidence(
        raw,
        run=receipt["run_id"],
        attempt=receipt["run_attempt"],
        source=source,
        control=control,
        tools=native["tools_revision"],
        mode="metadata",
        begin=verified_at - timedelta(minutes=15),
        end=verified_at,
    )
    return evidence["inventory"]


def verify_host_observation(bundle, source, trusted_host_pin, now):
    require(set(bundle) == {"evidence", "evidence_sha256"})
    evidence = bundle["evidence"]
    require(bundle["evidence_sha256"] == sha(canonical(evidence) + b"\n"))
    require(
        set(evidence)
        == {
            "kind",
            "deployment_authorized",
            "reviewed_source_revision",
            "historical",
            "serving",
            "observed_at",
        }
    )
    require(
        evidence["kind"] == "trusted-host-historical-serving-observation-review-only"
        and evidence["deployment_authorized"] is False
        and evidence["reviewed_source_revision"] == source
    )
    fresh(evidence["observed_at"], now, timedelta(minutes=15))
    historic = evidence["historical"]
    require(
        historic
        == {
            "kind": "historical-receipt-audit-only",
            "deployment_authorized": False,
            "revision": LEGACY,
            "run_id": 49189382812,
            "run_attempt": 1,
            "job_id": 151323146947,
            "image": IMAGE,
            "receipt_sha256": HISTORIC,
        }
    )
    serving = evidence["serving"]
    require(
        set(serving)
        == {
            "host_pin_sha256",
            "route_sha256",
            "serving_slot",
            "serving_container_id",
            "serving_revision",
            "serving_manifest",
            "serving_diff_ids_sha256",
            "serving_driver_type",
            "origin_and_public_health",
        }
        and serving["host_pin_sha256"] == trusted_host_pin
        and serving["serving_revision"] == LEGACY
        and serving["serving_manifest"] == MANIFEST
        and serving["serving_diff_ids_sha256"] == DIFF_IDS
        and serving["serving_driver_type"] == "io.containerd.snapshotter.v1"
        and serving["origin_and_public_health"] is True
        and HASH.fullmatch(serving["route_sha256"])
        and HASH.fullmatch(serving["serving_container_id"])
        and re.fullmatch(
            r"hookstride-prod-private-(candidate|fallback|api)-4552257", serving["serving_slot"]
        )
    )
    return bundle["evidence_sha256"]


def review_publication_plan(
    *,
    owner_raw,
    owner_signature,
    observer_raw,
    observer_signature,
    owner_key,
    owner_pin,
    observer_key,
    observer_pin,
    host_key,
    host_key_pin,
    trusted_source,
    trusted_observer_actor,
    trusted_control_revision=CONTROL_REV,
    trusted_native_observer=None,
    trusted_enrollment_sha256,
    trusted_host_pin,
    trusted_inventory,
    trusted_challenge,
    now,
):
    """Review-only plan. Caller must independently pin keys, host and inventory.

    This does not issue credentials, registry access or publication authority.
    Actual writer must reverify everything under owner-exclusive package
    mutation, obtain separate explicit approval, and verify exact roundtrip.
    """
    require(
        len({owner_pin, observer_pin, host_key_pin}) == 3
        and len({owner_key, observer_key, host_key}) == 3
        and SHA.fullmatch(trusted_source)
        and HASH.fullmatch(trusted_host_pin)
        and HASH.fullmatch(trusted_enrollment_sha256)
    )
    validate_observer_pins(
        trusted_observer_actor, trusted_control_revision, trusted_native_observer
    )
    owner = parse(owner_raw)
    observer = parse(observer_raw)
    inventory_hash = verify_package_inventory(trusted_inventory)
    require(
        set(observer)
        == {
            "kind",
            "source_revision",
            "control_revision",
            "config",
            "host_observation",
            "host_signature_hex",
            "host_key_pin",
            "observer_actor",
            "native_verification",
            "nonce",
            "publication_enrollment_sha256",
            "inventory_sha256",
            "anonymous_denied",
            "private_acl_reviewed",
            "issued_at",
        }
        and observer["kind"] == "retained-bridge-publication-observer-v1"
        and observer["source_revision"] == trusted_source
        and observer["control_revision"] == trusted_control_revision
        and observer["config"] == CONFIG
        and observer["host_key_pin"] == host_key_pin
        and observer["observer_actor"] == trusted_observer_actor
        and observer["nonce"] == trusted_challenge
        and observer["publication_enrollment_sha256"] == trusted_enrollment_sha256
        and observer["inventory_sha256"] == inventory_hash
        and observer["anonymous_denied"] is True
        and observer["private_acl_reviewed"] is True
    )
    if trusted_native_observer is None:
        require(observer["native_verification"] is None)
    else:
        native_inventory = verify_native_receipt(
            observer["native_verification"],
            trusted_source,
            trusted_control_revision,
            trusted_native_observer,
            now,
        )
        require(verify_package_inventory(native_inventory) == inventory_hash)
    fresh(observer["issued_at"], now, timedelta(minutes=15))
    history_hash = verify_host_observation(
        observer["host_observation"], trusted_source, trusted_host_pin, now
    )
    require(re.fullmatch(r"[a-f0-9]{128}", observer["host_signature_hex"]))
    verify_signature(
        observer["host_observation"]["evidence"],
        bytes.fromhex(observer["host_signature_hex"]),
        HOST_DOMAIN,
        host_key,
        host_key_pin,
    )
    verify_signature(observer, observer_signature, OBSERVER_DOMAIN, observer_key, observer_pin)
    require(
        set(owner)
        == {
            "kind",
            "nonce",
            "source_revision",
            "control_revision",
            "config",
            "package",
            "new_tag",
            "publication_enrollment_sha256",
            "observer_sha256",
            "issued_at",
        }
        and owner["kind"] == "retained-bridge-publication-owner-review-v1"
        and owner["source_revision"] == trusted_source
        and owner["control_revision"] == trusted_control_revision
        and owner["config"] == CONFIG
        and owner["package"] == PACKAGE
        and owner["publication_enrollment_sha256"] == trusted_enrollment_sha256
        and owner["nonce"] == trusted_challenge
        and HASH.fullmatch(owner["nonce"])
        and owner["observer_sha256"] == sha(canonical(observer))
        and re.fullmatch(r"owner-bridge-[0-9]{10}-[0-9]{18,30}", owner["new_tag"])
    )
    fresh(owner["issued_at"], now, timedelta(minutes=15))
    verify_signature(owner, owner_signature, OWNER_DOMAIN, owner_key, owner_pin)
    return {
        "kind": "retained-bridge-publication-plan-review-only",
        "config": CONFIG,
        "package": PACKAGE,
        "new_tag": owner["new_tag"],
        "historical_observation_sha256": history_hash,
        "inventory_sha256": inventory_hash,
        "publication_enrollment_sha256": trusted_enrollment_sha256,
        "publication_authorized": False,
        "deployment_authorized": False,
    }
