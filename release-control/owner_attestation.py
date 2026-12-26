"""Offline proposal only. Not imported by any production admission path."""

import hashlib
import json
import re
from datetime import UTC, datetime, timedelta

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

SHA = re.compile(r"[0-9a-f]{40}")
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
HISTORIC = "8ae4c5f1f382a887689892888721d96af7b8c301dd3cd905badbe0c19b4c5812"
RECIPE = "4dfb2f874585553cb295812b77217cc6962c0450465c2d8f09f87ae8a25d660a"
PACKAGE = "ghcr.io/quarj0/hookstride-production-django-legacy-bridge"
CONTROL = "quarj0/hookstride-private-release-control"
FIELDS = frozenset(
    {
        "kind",
        "source_revision",
        "control_revision",
        "reviewed_tool_sha256",
        "historical_receipt_sha256",
        "recipe_sha256",
        "manifest",
        "config",
        "base_manifest",
        "base_config",
        "ordered_layers",
        "roundtrip_evidence_sha256",
        "issued_at",
        "package",
        "control_repository",
    }
)


def canonical(document):
    return json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()


def verify_owner_attestation(
    document,
    signature,
    *,
    owner_public_key,
    enrolled_fingerprint,
    independently_verified,
    now,
):
    """Verify signature plus equality to independently obtained local observations.

    Never derive owner_public_key/fingerprint or independently_verified from the
    submitted receipt. A trusted local reviewer must obtain them independently.
    Existing historical audit and exact registry round-trip verification, granular
    ACL check and anonymous denial are prerequisites to creating the expected data.
    """

    def require(condition):
        if not condition:
            raise ValueError("Owner-local evidence refused")

    require(isinstance(document, dict) and set(document) == FIELDS)
    require(document == independently_verified)
    require(document["kind"] == "hookstride-owner-local-publication-v1")
    require(document["package"] == PACKAGE and document["control_repository"] == CONTROL)
    require(
        SHA.fullmatch(document["source_revision"]) and SHA.fullmatch(document["control_revision"])
    )
    require(DIGEST.fullmatch(document["manifest"]) and DIGEST.fullmatch(document["config"]))
    require(
        document["base_manifest"]
        == "sha256:8bc1e01ef3e4df9b21e724f20020567ad8e9c51c19c38dd8ee2af7f225e6a30d"
    )
    require(
        document["base_config"]
        == "sha256:e93c973377c3d9dd0a0ec1838a0081b60ec4db7b657ba04647073381d5468626"
    )
    layers = document["ordered_layers"]
    require(
        isinstance(layers, list)
        and 3 <= len(layers) <= 128
        and all(isinstance(layer, str) and DIGEST.fullmatch(layer) for layer in layers)
    )

    require(
        document["historical_receipt_sha256"] == HISTORIC and document["recipe_sha256"] == RECIPE
    )
    require(
        all(
            re.fullmatch(r"[0-9a-f]{64}", document[key])
            for key in (
                "reviewed_tool_sha256",
                "roundtrip_evidence_sha256",
            )
        )
    )
    instant = datetime.fromisoformat(document["issued_at"])
    require(now.tzinfo is not None and instant.tzinfo is not None)
    require(timedelta(0) <= now.astimezone(UTC) - instant.astimezone(UTC) <= timedelta(hours=24))
    require(hashlib.sha256(owner_public_key).hexdigest() == enrolled_fingerprint)
    Ed25519PublicKey.from_public_bytes(owner_public_key).verify(
        signature,
        b"Hookstride owner-local publication evidence v1\x00" + canonical(document),
    )
    return {
        "kind": "verified-owner-local-attestation-review-only",
        "manifest": document["manifest"],
        "config": document["config"],
        "deployment_authorized": False,
    }
