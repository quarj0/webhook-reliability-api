"""No network or production credentials: historical audit rejection tests."""

import hashlib
import json
import unittest
from datetime import UTC, datetime
from unittest.mock import Mock, patch

import production_candidate_admission as admission
import production_legacy_receipt_audit as historical


class HistoricalAuditTests(unittest.TestCase):
    def setUp(self):
        self.run = {
            "id": historical.RUN,
            "run_attempt": historical.ATTEMPT,
            "workflow_id": admission.WORKFLOW_ID,
            "path": ".github/workflows/ci.yml",
            "event": "push",
            "head_branch": "main",
            "head_sha": historical.REVISION,
            "status": "completed",
            "conclusion": "success",
            "repository": {"full_name": admission.REPOSITORY},
            "head_repository": {"full_name": admission.REPOSITORY},
        }
        self.job = {
            "id": historical.JOB,
            "run_id": historical.RUN,
            "run_attempt": historical.ATTEMPT,
            "head_sha": historical.REVISION,
            "name": "docker",
            "status": "completed",
            "conclusion": "success",
            "check_run_url": (
                f"https://api.github.com/repos/{admission.REPOSITORY}/check-runs/{historical.JOB}"
            ),
            "completed_at": "2026-12-14T01:16:39Z",
            "steps": [
                {"name": name, "status": "completed", "conclusion": "success"}
                for name in (admission.BUILD_STEP, admission.R2_STEP)
            ],
        }
        self.page = {"total_count": 1, "jobs": [self.job]}
        self.client = Mock()
        self.bucket = Mock()
        self.client.metadata.side_effect = [self.run, self.page, self.run, self.page]
        self.receipt = {
            "schema_version": 1,
            "repository": admission.REPOSITORY,
            "branch": "main",
            "revision": historical.REVISION,
            "run_id": historical.RUN,
            "run_attempt": historical.ATTEMPT,
            "image": historical.IMAGE,
        }
        self.set_receipt()
        clock = patch.object(admission, "datetime", wraps=datetime)
        self.clock = clock.start()
        self.addCleanup(clock.stop)
        self.clock.now.return_value = datetime(2026, 12, 23, tzinfo=UTC)

    def set_receipt(self):
        self.data = json.dumps(self.receipt).encode()
        self.digest = hashlib.sha256(self.data).hexdigest()
        self.bucket.read.return_value = self.data
        self.client.job_log.return_value = (
            admission.RECEIPT_HASH_MARKER + self.digest.encode() + b"\n"
        )

    def audit_fixture(self):
        # Synthetic bytes have their own pin; the actual CLI pin is immutable.
        with patch.object(historical, "RECEIPT_SHA256", self.digest):
            return historical.audit(self.client, self.bucket)

    def test_valid_historical_evidence_is_not_deployment_authority(self):
        result = self.audit_fixture()
        self.assertEqual(result["kind"], "historical-receipt-audit-only")
        self.assertIs(result["deployment_authorized"], False)
        self.assertEqual(result["image"], historical.IMAGE)
        self.bucket.read.assert_called_once_with(
            historical.REVISION, historical.RUN, historical.ATTEMPT,
        )
        self.client.job_log.assert_called_once_with(historical.JOB)

    def test_wrong_attempt_refused_before_bucket_read(self):
        self.run["run_attempt"] = 2
        with self.assertRaises(ValueError):
            self.audit_fixture()
        self.bucket.read.assert_not_called()

    def test_wrong_job_refused_before_bucket_read(self):
        self.job["id"] += 1
        with self.assertRaises(ValueError):
            self.audit_fixture()
        self.bucket.read.assert_not_called()

    def test_incomplete_jobs_refused(self):
        self.page["total_count"] = 2
        with self.assertRaises(ValueError):
            self.audit_fixture()
        self.bucket.read.assert_not_called()

    def test_wrong_historical_revision_refused(self):
        self.run["head_sha"] = "a" * 40
        with self.assertRaises(ValueError):
            self.audit_fixture()
        self.bucket.read.assert_not_called()

    def test_expired_receipt_refused(self):
        self.clock.now.return_value = datetime(2026, 12, 29, tzinfo=UTC)
        with self.assertRaises(ValueError):
            self.audit_fixture()
        self.bucket.read.assert_not_called()

    def test_tampered_bucket_bytes_refused(self):
        self.bucket.read.return_value = self.data + b" "
        with self.assertRaises(ValueError):
            self.audit_fixture()
        self.client.job_log.assert_not_called()

    def test_wrong_log_checksum_refused(self):
        self.client.job_log.return_value = admission.RECEIPT_HASH_MARKER + b"0" * 64
        with self.assertRaises(ValueError):
            self.audit_fixture()

    def test_different_image_refused_even_with_matching_receipt_checksum(self):
        self.receipt["image"] = historical.IMAGE.rsplit(":", 1)[0] + ":" + "a" * 64
        self.set_receipt()
        with self.assertRaises(ValueError):
            self.audit_fixture()

    def test_run_changed_during_audit_refused(self):
        changed = dict(self.run, run_attempt=2)
        self.client.metadata.side_effect = [self.run, self.page, changed]
        with self.assertRaises(ValueError):
            self.audit_fixture()

    def test_jobs_changed_during_audit_refused(self):
        self.client.metadata.side_effect = [
            self.run, self.page, self.run, {"total_count": 0, "jobs": []},
        ]
        with self.assertRaises(ValueError):
            self.audit_fixture()


if __name__ == "__main__":
    unittest.main()
