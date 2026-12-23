"""Verify registry round-trip bytes for the reviewed legacy bridge.

This is a pure evidence check, not publication, host admission or deployment.
The caller must supply the digest and config ID from its own verified build
and push, not values taken from an untrusted receipt or mutable tag.
"""

import hashlib
import json
import re

from production_candidate_admission import _unique_fields
from production_legacy_receipt_audit import IMAGE, REVISION

BASE_CONFIG = "sha256:e93c973377c3d9dd0a0ec1838a0081b60ec4db7b657ba04647073381d5468626"
BASE_DIFF_IDS = "417c562df8535efc0371d4c0312072c741d554be93a2d66de311ac72e05022b3"
RECIPE_REVISION = "7664b0fde995856835c5ee3c2163a901cccc5b3d"
RECIPE_SHA256 = "4dfb2f874585553cb295812b77217cc6962c0450465c2d8f09f87ae8a25d660a"
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
MANIFEST_TYPE = "application/vnd.docker.distribution.manifest.v2+json"
CONFIG_TYPE = "application/vnd.docker.container.image.v1+json"
LAYER_TYPE = "application/vnd.docker.image.rootfs.diff.tar.gzip"
MAX_BYTES = 1 << 20


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


def document(data, expected):
    require(
        isinstance(data, bytes) and 0 < len(data) <= MAX_BYTES
        and isinstance(expected, str) and DIGEST.fullmatch(expected)
        and digest(data) == expected,
        "Registry document digest or size mismatch.",
    )
    result = json.loads(data.decode("utf-8"), object_pairs_hook=_unique_fields)
    require(isinstance(result, dict), "Expected registry object.")
    return result


def descriptor(value, media_type):
    require(
        isinstance(value, dict) and set(value) == {"mediaType", "size", "digest"}
        and value["mediaType"] == media_type
        and type(value["size"]) is int and value["size"] > 0
        and isinstance(value["digest"], str) and DIGEST.fullmatch(value["digest"]),
        "Unexpected registry descriptor.",
    )
    return value


def manifest(data, expected, count):
    value = document(data, expected)
    require(
        set(value) == {"schemaVersion", "mediaType", "config", "layers"}
        and type(value["schemaVersion"]) is int and value["schemaVersion"] == 2
        and value["mediaType"] == MANIFEST_TYPE
        and isinstance(value["layers"], list) and len(value["layers"]) == count,
        "Expected exact single-platform Docker manifest.",
    )
    descriptor(value["config"], CONFIG_TYPE)
    for layer in value["layers"]:
        descriptor(layer, LAYER_TYPE)
    return value


def config(data, expected, manifest_doc):
    value = document(data, expected)
    require(
        manifest_doc["config"]["digest"] == expected
        and manifest_doc["config"]["size"] == len(data)
        and value.get("os") == "linux" and value.get("architecture") == "amd64"
        and isinstance(value.get("config"), dict),
        "Registry config descriptor or platform mismatch.",
    )
    root = value.get("rootfs")
    require(
        isinstance(root, dict) and root.get("type") == "layers"
        and isinstance(root.get("diff_ids"), list)
        and len(root["diff_ids"]) == len(manifest_doc["layers"])
        and all(isinstance(x, str) and DIGEST.fullmatch(x) for x in root["diff_ids"]),
        "Unexpected rootfs diff IDs.",
    )
    return value


def verify_roundtrip(
    *, base_manifest, base_config, bridge_manifest, bridge_config,
    pushed_manifest_digest, built_config_id, built_diff_ids,
):
    base = manifest(base_manifest, IMAGE.rsplit("@", 1)[1], 7)
    old = config(base_config, BASE_CONFIG, base)
    layers = old["rootfs"]["diff_ids"]
    ordered = (json.dumps(layers, separators=(",", ":")) + "\n").encode()
    require(digest(ordered) == "sha256:" + BASE_DIFF_IDS, "Legacy layer order mismatch.")
    new = manifest(bridge_manifest, pushed_manifest_digest, 9)
    require(
        pushed_manifest_digest != IMAGE.rsplit("@", 1)[1] and built_config_id != BASE_CONFIG,
        "Bridge must be distinct from predecessor.",
    )
    actual = config(bridge_config, built_config_id, new)
    require(
        new["layers"][:7] == base["layers"]
        and actual["rootfs"]["diff_ids"][:7] == layers
        and isinstance(built_diff_ids, list)
        and actual["rootfs"]["diff_ids"] == built_diff_ids,
        "Registry layer identity differs from verified local build.",
    )
    expected = dict(old["config"])
    labels = expected.get("Labels")
    require(
        isinstance(labels, dict) and labels.get("org.opencontainers.image.revision") == REVISION,
        "Unexpected predecessor revision.",
    )
    expected["Labels"] = {
        **labels,
        "org.opencontainers.image.revision": RECIPE_REVISION,
        "io.hookstride.legacy.bridge.recipe.sha256": RECIPE_SHA256,
        "io.hookstride.legacy.bridge.base.revision": REVISION,
    }
    require(actual["config"] == expected, "Unexpected runtime configuration change.")
    return {
        "kind": "legacy-bridge-registry-roundtrip-only",
        "deployment_authorized": False,
        "base": IMAGE,
        "bridge_manifest_digest": pushed_manifest_digest,
        "bridge_config_id": built_config_id,
        "recipe_revision": RECIPE_REVISION,
        "recipe_sha256": RECIPE_SHA256,
        "layer_count": 9,
    }
