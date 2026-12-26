"""Synthetic publication evidence tests, without credentials or network."""

import hashlib
import json
import unittest
from datetime import UTC, datetime
from unittest.mock import patch

import production_legacy_bridge_publication_evidence as proof


class PublicationEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.revision = "a" * 40
        self.run = {
            "id": 123, "run_attempt": 1, "workflow_id": 456,
            "path": proof.WORKFLOW, "event": "workflow_dispatch",
            "head_branch": "main", "head_sha": self.revision,
            "status": "completed", "conclusion": "success",
            "repository": {"full_name": proof.REPOSITORY},
            "head_repository": {"full_name": proof.REPOSITORY},
        }
        self.job = {
            "id": 789, "run_id": 123, "run_attempt": 1, "name": "publish",
            "head_sha": self.revision, "status": "completed", "conclusion": "success",
            "check_run_url": f"https://api.github.com/repos/{proof.REPOSITORY}/check-runs/789",
            "completed_at": "2026-12-23T22:00:00Z",
            "steps": [
                {"name": name, "status": "completed", "conclusion": "success"}
                for name in proof.STEPS
            ],
        }
        manifest = "sha256:" + "b" * 64
        self.receipt = {
            "kind": "legacy-bridge-registry-roundtrip-only",
            "deployment_authorized": False,
            "base": proof.IMAGE,
            "recipe_revision": proof.RECIPE_REVISION,
            "recipe_sha256": proof.RECIPE_SHA256,
            "layer_count": 9,
            "repository": proof.REPOSITORY,
            "publication_workflow": proof.WORKFLOW,
            "historical_run": proof.RUN,
            "historical_attempt": proof.ATTEMPT,
            "historical_job": proof.JOB,
            "historical_revision": proof.REVISION,
            "historical_config_id": proof.BASE_CONFIG,
            "historical_diff_ids_sha256": proof.BASE_DIFF_IDS,
            "overlay_sha256": dict(proof.OVERLAY),
            "publication_run": 123,
            "publication_attempt": 1,
            "publication_revision": self.revision,
            "historical_receipt_sha256_expected": proof.RECEIPT_SHA256,
            "published": True,
            "bridge_image": f"{proof.PACKAGE}@{manifest}",
            "bridge_manifest_digest": manifest,
            "bridge_config_id": "sha256:" + "c" * 64,
        }
        clock = patch.object(proof, "datetime", wraps=datetime)
        self.clock = clock.start()
        self.addCleanup(clock.stop)
        self.clock.now.return_value = datetime(2026, 12, 23, 23, tzinfo=UTC)

    def verify(self, **overrides):
        data = (json.dumps(self.receipt, sort_keys=True, separators=(",", ":")) + "\n").encode()
        log = proof.MARKER + hashlib.sha256(data).hexdigest().encode() + b"\n"
        args = {
            "reviewed_revision": self.revision, "workflow_id": 456,
            "run_id": 123, "attempt": 1, "run": self.run, "jobs": [self.job],
            "data": data, "log": log,
        }
        args.update(overrides)
        return proof.verify_publication(**args)

    def test_valid_evidence_never_authorizes_deployment(self):
        result = self.verify()
        self.assertIs(result["deployment_authorized"], False)
        self.assertEqual(result["image"], self.receipt["bridge_image"])

    def test_wrong_workflow_rejected(self):
        with self.assertRaises(ValueError):
            self.verify(workflow_id=457)

    def test_wrong_event_rejected(self):
        self.run["event"] = "push"
        with self.assertRaises(ValueError):
            self.verify()

    def test_wrong_attempt_rejected(self):
        self.job["run_attempt"] = 2
        with self.assertRaises(ValueError):
            self.verify()

    def test_missing_privacy_check_rejected(self):
        self.job["steps"] = [
            step for step in self.job["steps"]
            if step["name"] != "Recheck package privacy after publication"
        ]
        with self.assertRaises(ValueError):
            self.verify()

    def test_duplicate_job_rejected(self):
        with self.assertRaises(ValueError):
            self.verify(jobs=[self.job, self.job])

    def test_mutable_tag_rejected(self):
        self.receipt["bridge_image"] = proof.PACKAGE + ":latest"
        with self.assertRaises(ValueError):
            self.verify()

    def test_other_package_rejected(self):
        self.receipt["bridge_image"] = proof.IMAGE
        with self.assertRaises(ValueError):
            self.verify()

    def test_wrong_historical_receipt_rejected(self):
        self.receipt["historical_receipt_sha256_expected"] = "0" * 64
        with self.assertRaises(ValueError):
            self.verify()

    def test_changed_overlay_rejected(self):
        self.receipt["overlay_sha256"]["apps/billing/refunds.py"] = "0" * 64
        with self.assertRaises(ValueError):
            self.verify()

    def test_authority_claim_rejected(self):
        self.receipt["deployment_authorized"] = True
        with self.assertRaises(ValueError):
            self.verify()

    def test_wrong_log_checksum_rejected(self):
        with self.assertRaises(ValueError):
            self.verify(log=proof.MARKER + b"0" * 64 + b"\n")

    def test_expired_evidence_rejected(self):
        self.clock.now.return_value = datetime(2027, 1, 8, tzinfo=UTC)
        with self.assertRaises(ValueError):
            self.verify()


if __name__ == "__main__":
    unittest.main()
