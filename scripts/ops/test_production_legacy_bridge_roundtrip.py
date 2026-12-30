"""Synthetic registry round-trip checks; no registry credentials or network."""

import hashlib
import json
import unittest
from copy import deepcopy
from unittest.mock import patch

import production_legacy_bridge_roundtrip as bridge


def raw(value):
    return json.dumps(value, separators=(",", ":")).encode()


def descriptor(media_type, data):
    return {"mediaType": media_type, "size": len(data), "digest": bridge.digest(data)}


class BridgeRoundtripTests(unittest.TestCase):
    def setUp(self):
        self.layers = [
            descriptor(bridge.LAYER_TYPE, f"compressed-{i}".encode()) for i in range(9)
        ]
        self.diff_ids = [bridge.digest(f"uncompressed-{i}".encode()) for i in range(9)]
        self.old = {
            "os": "linux",
            "architecture": "amd64",
            "rootfs": {"type": "layers", "diff_ids": self.diff_ids[:7]},
            "config": {
                "User": "10001",
                "Entrypoint": ["python"],
                "Labels": {"org.opencontainers.image.revision": bridge.REVISION},
            },
        }
        self.new = deepcopy(self.old)
        self.new["rootfs"]["diff_ids"] = self.diff_ids[:]
        self.new["config"]["Labels"].update({
            "org.opencontainers.image.revision": bridge.RECIPE_REVISION,
            "io.hookstride.legacy.bridge.recipe.sha256": bridge.RECIPE_SHA256,
            "io.hookstride.legacy.bridge.base.revision": bridge.REVISION,
        })
        self.old_manifest = self.make_manifest(self.old, self.layers[:7])
        self.new_manifest = self.make_manifest(self.new, self.layers)

    def make_manifest(self, config, layers):
        return {
            "schemaVersion": 2,
            "mediaType": bridge.MANIFEST_TYPE,
            "config": descriptor(bridge.CONFIG_TYPE, raw(config)),
            "layers": deepcopy(layers),
        }

    def verify(self, **overrides):
        old_manifest = raw(self.old_manifest)
        old_config = raw(self.old)
        new_manifest = raw(self.new_manifest)
        new_config = raw(self.new)
        inputs = {
            "base_manifest": old_manifest,
            "base_config": old_config,
            "bridge_manifest": new_manifest,
            "bridge_config": new_config,
            "pushed_manifest_digest": bridge.digest(new_manifest),
            "built_config_id": bridge.digest(new_config),
            "built_diff_ids": self.diff_ids,
        }
        inputs.update(overrides)
        ordered = raw(self.diff_ids[:7]) + b"\n"
        with (
            patch.object(bridge, "IMAGE", "test@" + bridge.digest(old_manifest)),
            patch.object(bridge, "BASE_CONFIG", bridge.digest(old_config)),
            patch.object(bridge, "BASE_DIFF_IDS", hashlib.sha256(ordered).hexdigest()),
        ):
            return bridge.verify_roundtrip(**inputs)

    def test_exact_roundtrip_is_not_deployment_authority(self):
        result = self.verify()
        self.assertIs(result["deployment_authorized"], False)
        self.assertEqual(result["layer_count"], 9)

    def test_mutated_manifest_bytes_rejected(self):
        with self.assertRaises(ValueError):
            self.verify(bridge_manifest=raw(self.new_manifest) + b" ")

    def test_wrong_local_config_id_rejected(self):
        with self.assertRaises(ValueError):
            self.verify(built_config_id="sha256:" + "0" * 64)

    def test_wrong_local_layer_identity_rejected(self):
        with self.assertRaises(ValueError):
            self.verify(built_diff_ids=list(reversed(self.diff_ids)))

    def test_replaced_base_layer_rejected(self):
        self.new_manifest["layers"][0] = self.layers[-1]
        with self.assertRaises(ValueError):
            self.verify()

    def test_runtime_user_change_rejected_even_with_matching_digests(self):
        self.new["config"]["User"] = "0"
        self.new_manifest = self.make_manifest(self.new, self.layers)
        with self.assertRaises(ValueError):
            self.verify()

    def test_recipe_change_rejected_even_with_matching_digests(self):
        self.new["config"]["Labels"]["io.hookstride.legacy.bridge.recipe.sha256"] = "bad"
        self.new_manifest = self.make_manifest(self.new, self.layers)
        with self.assertRaises(ValueError):
            self.verify()

    def test_wrong_platform_rejected(self):
        self.new["architecture"] = "arm64"
        self.new_manifest = self.make_manifest(self.new, self.layers)
        with self.assertRaises(ValueError):
            self.verify()

    def test_unexpected_manifest_index_rejected(self):
        self.new_manifest["manifests"] = []
        with self.assertRaises(ValueError):
            self.verify()

    def test_config_size_mismatch_rejected(self):
        self.new_manifest["config"]["size"] += 1
        with self.assertRaises(ValueError):
            self.verify()

    def test_duplicate_manifest_field_rejected(self):
        data = raw(self.new_manifest)
        data = b'{"schemaVersion":2,' + data[1:]
        with self.assertRaises(ValueError):
            self.verify(bridge_manifest=data, pushed_manifest_digest=bridge.digest(data))


if __name__ == "__main__":
    unittest.main()
