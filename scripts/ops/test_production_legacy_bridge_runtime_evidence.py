"""Exercise exact runtime binding without accessing production or credentials."""

import copy
import hashlib
import json
import unittest
from unittest.mock import Mock, patch

import production_legacy_bridge_runtime_evidence as evidence


class RuntimeEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.client = Mock()
        self.bucket = Mock()
        self.revision = "a" * 40
        self.ref = {
            "ref": "refs/heads/main",
            "object": {"type": "commit", "sha": self.revision},
        }
        self.client.metadata.return_value = self.ref
        django = "ghcr.io/quarj0/hookstride-production-django@sha256:" + "b" * 64
        self.runtime = {
            "revision": self.revision, "run_id": 100, "run_attempt": 1,
            "image": django,
            "images": {
                "django": django,
                "go": "ghcr.io/quarj0/hookstride-production-go@sha256:" + "c" * 64,
                "go_egress": "ghcr.io/quarj0/hookstride-production-go-egress@sha256:" + "d" * 64,
            },
        }
        self.pin = copy.deepcopy(self.runtime)
        self.audit = self.start_patch("audit", {"deployment_authorized": False})
        self.bridge = self.start_patch("retrieve_publication", {"deployment_authorized": False})
        self.verify = self.start_patch("verified_runtime_candidate", self.runtime)

    def start_patch(self, name, result):
        context = patch.object(evidence, name, return_value=result)
        self.addCleanup(context.stop)
        return context.start()

    def bundle(self):
        return evidence.verify_bundle(
            self.client, self.bucket, publication_revision="e" * 40,
            publication_workflow_id=123, publication_run=456,
            publication_attempt=1, desired_runtime=self.pin,
        )

    def test_binds_independent_verifiers_and_canonical_digest(self):
        result = self.bundle()
        payload = result["evidence"]
        self.assertIs(payload["deployment_authorized"], False)
        self.assertEqual(payload["desired_runtime"], self.runtime)
        raw = (json.dumps(payload, sort_keys=True, separators=(",", ":")) + "\n").encode()
        self.assertEqual(result["evidence_sha256"], hashlib.sha256(raw).hexdigest())
        self.audit.assert_called_once_with(self.client, self.bucket)
        self.bridge.assert_called_once_with(
            self.client, reviewed_revision="e" * 40, workflow_id=123,
            run_id=456, attempt=1,
        )
        self.verify.assert_called_once_with(self.client, 100, self.bucket)

    def test_missing_pin_rejected_before_reads(self):
        self.pin.pop("images")
        with self.assertRaises(ValueError):
            self.bundle()
        self.client.metadata.assert_not_called()

    def test_stale_main_rejected(self):
        self.pin["revision"] = "f" * 40
        with self.assertRaises(ValueError):
            self.bundle()
        self.audit.assert_not_called()

    def test_changed_go_digest_rejected(self):
        self.pin["images"]["go"] += "0"
        with self.assertRaises(ValueError):
            self.bundle()

    def test_wrong_runtime_attempt_rejected(self):
        self.pin["run_attempt"] = 2
        with self.assertRaises(ValueError):
            self.bundle()

    def test_main_moves_after_verification(self):
        moved = copy.deepcopy(self.ref)
        moved["object"]["sha"] = "f" * 40
        self.client.metadata.side_effect = [self.ref, moved]
        with self.assertRaises(ValueError):
            self.bundle()

    def test_historical_failure_stops_binding(self):
        self.audit.side_effect = ValueError("Historical evidence expired")
        with self.assertRaises(ValueError):
            self.bundle()
        self.bridge.assert_not_called()

    def test_bridge_failure_stops_binding(self):
        self.bridge.side_effect = ValueError("Publication evidence mismatch")
        with self.assertRaises(ValueError):
            self.bundle()
        self.verify.assert_not_called()


if __name__ == "__main__":
    unittest.main()
