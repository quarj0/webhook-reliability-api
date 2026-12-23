"""Exercise publication artifact bounds and exact-run retrieval without network."""

import hashlib
import io
import unittest
import zipfile
from unittest.mock import Mock, patch

import production_legacy_bridge_publication_reader as reader


def archive(entries):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as output:
        for name, data in entries:
            output.writestr(name, data)
    return buffer.getvalue()


def digest(raw):
    return "sha256:" + hashlib.sha256(raw).hexdigest()


class PublicationReaderTests(unittest.TestCase):
    def setUp(self):
        self.revision = "a" * 40
        self.data = b'{"deployment_authorized":false}'
        self.archive = archive([(reader.FILENAME, self.data)])
        self.run = {"id": 123}
        self.jobs = {"total_count": 1, "jobs": [{"id": 789, "name": "publish"}]}
        self.artifact = {
            "id": 456,
            "name": "legacy-bridge-publication-123-1",
            "expired": False,
            "workflow_run": {"id": 123, "head_sha": self.revision},
            "digest": digest(self.archive),
        }
        self.artifacts = {"total_count": 1, "artifacts": [self.artifact]}
        self.client = Mock()
        self.client.metadata.side_effect = self.metadata
        self.client.archive.return_value = self.archive
        self.client.job_log.return_value = b"trusted log"

    def metadata(self, path):
        if "/jobs?" in path:
            return self.jobs
        if "/artifacts?" in path:
            return self.artifacts
        return self.run

    def retrieve(self):
        return reader.retrieve_publication(
            self.client, reviewed_revision=self.revision, workflow_id=10,
            run_id=123, attempt=1,
        )

    def test_archive_bytes(self):
        self.assertEqual(reader.read_archive(self.archive, digest(self.archive)), self.data)

    def test_archive_wrong_digest(self):
        with self.assertRaises(ValueError):
            reader.read_archive(self.archive, "sha256:" + "0" * 64)

    def test_archive_extra_member(self):
        raw = archive([(reader.FILENAME, self.data), ("other", b"extra")])
        with self.assertRaises(ValueError):
            reader.read_archive(raw, digest(raw))

    def test_archive_wrong_path(self):
        raw = archive([("../" + reader.FILENAME, self.data)])
        with self.assertRaises(ValueError):
            reader.read_archive(raw, digest(raw))

    def test_archive_oversized_payload(self):
        raw = archive([(reader.FILENAME, b"a" * (reader.MAX_RECEIPT_BYTES + 1))])
        with self.assertRaises(ValueError):
            reader.read_archive(raw, digest(raw))

    def test_retrieval_binds_exact_evidence(self):
        with patch.object(reader, "verify_publication") as verify:
            verify.return_value = {"deployment_authorized": False}
            self.assertIs(self.retrieve()["deployment_authorized"], False)
            verify.assert_called_once_with(
                reviewed_revision=self.revision, workflow_id=10,
                run_id=123, attempt=1, run=self.run, jobs=self.jobs["jobs"],
                data=self.data, log=b"trusted log",
            )
        self.client.archive.assert_called_once_with(456)
        self.client.job_log.assert_called_once_with(789)

    def test_expired_artifact_rejected(self):
        self.artifact["expired"] = True
        with self.assertRaises(ValueError):
            self.retrieve()
        self.client.archive.assert_not_called()

    def test_other_attempt_artifact_rejected(self):
        self.artifact["name"] = "legacy-bridge-publication-123-2"
        with self.assertRaises(ValueError):
            self.retrieve()

    def test_incomplete_listing_rejected(self):
        self.artifacts["total_count"] = 2
        with self.assertRaises(ValueError):
            self.retrieve()

    def test_changed_metadata_rejected(self):
        self.client.metadata.side_effect = [
            self.run, self.jobs, self.artifacts, {"id": 999},
        ]
        with patch.object(reader, "verify_publication"):
            with self.assertRaises(ValueError):
                self.retrieve()


if __name__ == "__main__":
    unittest.main()
