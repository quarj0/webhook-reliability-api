import hashlib
import io
import json
import unittest
import zipfile

from production_candidate_admission import (
    RECEIPT_NAME,
    REPOSITORY,
    REQUIRED_STEPS,
    WORKFLOW_ID,
    admit_candidate,
)

REVISION = "a" * 40
IMAGE = "ghcr.io/quarj0/hookstride-production-django@sha256:" + "b" * 64


class CandidateAdmissionTests(unittest.TestCase):
    def setUp(self):
        self.receipt = {
            "schema_version": 1,
            "repository": REPOSITORY,
            "branch": "main",
            "revision": REVISION,
            "run_id": 123,
            "run_attempt": 2,
            "image": IMAGE,
        }
        self.run = {
            "id": 123,
            "workflow_id": WORKFLOW_ID,
            "path": ".github/workflows/ci.yml",
            "event": "push",
            "head_branch": "main",
            "head_sha": REVISION,
            "status": "completed",
            "conclusion": "success",
            "run_attempt": 2,
            "repository": {"full_name": REPOSITORY},
            "head_repository": {"full_name": REPOSITORY},
        }
        self.jobs = [{
            "name": "docker",
            "run_id": 123,
            "head_sha": REVISION,
            "status": "completed",
            "conclusion": "success",
            "steps": [
                {"name": name, "status": "completed", "conclusion": "success"}
                for name in REQUIRED_STEPS
            ],
        }]
        self.artifact = {
            "name": "hookstride-production-candidate-123-2",
            "expired": False,
            "workflow_run": {"id": 123, "head_sha": REVISION},
        }

    def archive(self, name=RECEIPT_NAME, contents=None):
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as packaged:
            packaged.writestr(name, json.dumps(self.receipt) if contents is None else contents)
        payload = stream.getvalue()
        self.artifact["digest"] = "sha256:" + hashlib.sha256(payload).hexdigest()
        return payload

    def admit(self, archive, revision=REVISION):
        return admit_candidate(
            main_revision=revision,
            run=self.run,
            jobs=self.jobs,
            artifact=self.artifact,
            archive=archive,
        )

    def test_admits_pinned_image_from_exact_current_successful_run(self):
        self.assertEqual(self.admit(self.archive()), IMAGE)

    def test_denies_stale_main_and_wrong_workflow(self):
        with self.assertRaises(ValueError):
            self.admit(self.archive(), revision="c" * 40)
        self.run["workflow_id"] += 1
        with self.assertRaises(ValueError):
            self.admit(self.archive())

    def test_denies_failed_or_non_push_run(self):
        for field, value in (("conclusion", "failure"), ("event", "pull_request")):
            with self.subTest(field=field):
                original, self.run[field] = self.run[field], value
                with self.assertRaises(ValueError):
                    self.admit(self.archive())
                self.run[field] = original

    def test_denies_missing_step_or_wrong_attempt(self):
        self.jobs[0]["steps"][0]["conclusion"] = "skipped"
        with self.assertRaises(ValueError):
            self.admit(self.archive())
        self.jobs[0]["steps"][0]["conclusion"] = "success"
        self.run["run_attempt"] -= 1
        with self.assertRaises(ValueError):
            self.admit(self.archive())

    def test_denies_tampering_or_expired_artifact(self):
        archive = self.archive()
        with self.assertRaises(ValueError):
            self.admit(archive + b"extra")
        self.artifact["expired"] = True
        with self.assertRaises(ValueError):
            self.admit(archive)

    def test_denies_noncanonical_or_oversized_receipt(self):
        for name, contents in (
            ("../" + RECEIPT_NAME, None),
            (RECEIPT_NAME, "x" * 3000),
            (RECEIPT_NAME, '{"schema_version":1,"schema_version":1}'),
        ):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.admit(self.archive(name, contents))

    def test_denies_mutable_tag_or_wrong_package(self):
        for image in (
            "ghcr.io/quarj0/hookstride-production-django:latest",
            IMAGE.replace("production", "staging"),
        ):
            with self.subTest(image=image), self.assertRaises(ValueError):
                self.receipt["image"] = image
                self.admit(self.archive())
