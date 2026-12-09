import hashlib
import io
import json
import unittest
import zipfile
from urllib.error import HTTPError
from datetime import datetime, timezone

from production_candidate_admission import (
    ANNOTATION_PATH,
    ANNOTATION_STEP,
    ANNOTATION_TITLE,
    GITHUB_ACTIONS_APP_ID,
    RECEIPT_NAME,
    REHEARSAL_STEP,
    REPOSITORY,
    REQUIRED_STEPS,
    WORKFLOW_ID,
    admit_annotation,
    admit_candidate,
)
from verify_production_candidate import GitHub, verified_candidate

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

    def test_host_adapter_uses_exact_attempt_and_rechecks_main(self):
        class Client:
            def __init__(self, suite):
                self.suite = suite
                self.paths = []
                self.revision = REVISION

            def metadata(self, path):
                self.paths.append(path)
                if path == "/git/ref/heads/main":
                    return {"ref": "refs/heads/main", "object": {
                        "type": "commit", "sha": self.revision,
                    }}
                if path == "/actions/runs/123":
                    return self.suite.run
                if path == "/actions/runs/123/attempts/2/jobs?per_page=100":
                    return {"total_count": 1, "jobs": self.suite.jobs}
                if path == (
                    "/actions/runs/123/artifacts?"
                    "name=hookstride-production-candidate-123-2&per_page=100"
                ):
                    return {"total_count": 1, "artifacts": [{**self.suite.artifact, "id": 42}]}
                raise AssertionError(path)

            def archive(self, artifact_id):
                self.suite.assertEqual(artifact_id, 42)
                return archive

        archive = self.archive()
        client = Client(self)
        self.assertEqual(verified_candidate(client, 123)["image"], IMAGE)
        self.assertEqual(client.paths.count("/git/ref/heads/main"), 2)
        original = client.archive

        def main_moved(artifact_id):
            client.revision = "c" * 40
            return original(artifact_id)

        client.archive = main_moved
        with self.assertRaisesRegex(ValueError, "Main moved"):
            verified_candidate(client, 123)

    def test_artifact_download_never_forwards_bearer_credentials(self):
        client = GitHub("test-token")

        class Download:
            def __init__(self, location):
                self.location = location
                self.requests = []

            def open(self, request, timeout):
                self.requests.append(request)
                if len(self.requests) == 1:
                    raise HTTPError(
                        request.full_url, 302, "Found", {"Location": self.location}, io.BytesIO(),
                    )
                return io.BytesIO(b"archive")

        client.opener = Download("https://test.blob.core.windows.net/path?signature=example")
        self.assertEqual(client.archive(42), b"archive")
        first, second = client.opener.requests
        self.assertEqual(first.get_header("Authorization"), "Bearer test-token")
        self.assertIsNone(second.get_header("Authorization"))
        client.opener = Download("https://outside.example/archive")
        with self.assertRaises(ValueError):
            client.archive(42)
        self.assertEqual(len(client.opener.requests), 1)


class AnnotationAdmissionTests(unittest.TestCase):
    def setUp(self):
        old = CandidateAdmissionTests()
        old.setUp()
        self.run = {**old.run, "check_suite_id": 321}
        self.jobs = [{
            **old.jobs[0], "run_attempt": 2, "id": 42,
            "check_run_url": f"https://api.github.com/repos/{REPOSITORY}/check-runs/42",
            "steps": [
                {"name": name, "status": "completed", "conclusion": "success"}
                for name in (REHEARSAL_STEP, ANNOTATION_STEP)
            ],
        }]
        self.check = {
            "id": 42, "name": "docker", "head_sha": REVISION,
            "details_url": f"https://github.com/{REPOSITORY}/actions/runs/123/job/42",
            "status": "completed", "conclusion": "success", "check_suite": {"id": 321},
            "app": {"id": GITHUB_ACTIONS_APP_ID, "slug": "github-actions"},
            "completed_at": "2026-12-09T12:00:00Z",
            "output": {"annotations_count": 1},
        }
        message = json.dumps(old.receipt)
        self.annotations = [{
            "title": ANNOTATION_TITLE, "start_line": 1, "end_line": 1, "path": ANNOTATION_PATH,
            "annotation_level": "notice", "message": message,
        }]
        self.log = (
            f"2026-12-09T11:59:54.1234567Z Hookstride production receipt SHA256: "
            f"{hashlib.sha256(message.encode('ascii')).hexdigest()}\n"
        ).encode("ascii")
        self.now = datetime(2026, 12, 9, 12, 15, tzinfo=timezone.utc)

    def admit(self):
        return admit_annotation(
            main_revision=REVISION, run=self.run, jobs=self.jobs, check=self.check,
            annotations=self.annotations, job_log=self.log, now=self.now,
        )

    def test_exact_check_and_job_log(self):
        self.assertEqual(self.admit(), IMAGE)

    def test_refuses_tampered_notice_and_duplicate_checksum(self):
        original = self.annotations[0]["message"]
        self.annotations[0]["message"] = original.replace("b" * 64, "c" * 64)
        with self.assertRaisesRegex(ValueError, "checksum"):
            self.admit()
        self.annotations[0]["message"] = original
        self.log *= 2
        with self.assertRaisesRegex(ValueError, "checksum"):
            self.admit()

    def test_refuses_wrong_app_suite_attempt_and_failed_step(self):
        for obj, key, bad in (
            (self.check, "app", {"id": 3, "slug": "github-actions"}),
            (self.check, "check_suite", {"id": 322}),
            (self.jobs[0], "run_attempt", 1),
            (self.jobs[0]["steps"][1], "conclusion", "failure"),
        ):
            with self.subTest(key=key):
                good, obj[key] = obj[key], bad
                with self.assertRaises(ValueError):
                    self.admit()
                obj[key] = good

    def test_refuses_missing_duplicate_and_expired_evidence(self):
        self.annotations.append(dict(self.annotations[0]))
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            self.admit()
        self.check["output"]["annotations_count"] = 2
        with self.assertRaisesRegex(ValueError, "one canonical"):
            self.admit()
        self.annotations[:] = []
        self.check["output"]["annotations_count"] = 0
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            self.admit()
        self.check["completed_at"] = "2026-11-21T12:00:00Z"
        with self.assertRaisesRegex(ValueError, "expired"):
            self.admit()

    def test_adapter_uses_exact_check_and_log_without_artifact_fallback(self):
        owner = self

        class Client:
            def metadata(self, path):
                if path == "/git/ref/heads/main":
                    return {"ref": "refs/heads/main", "object": {"type": "commit", "sha": REVISION}}
                if path == "/actions/runs/123":
                    return owner.run
                if path == "/actions/runs/123/attempts/2/jobs?per_page=100":
                    return {"total_count": 1, "jobs": owner.jobs}
                if path == "/check-runs/42":
                    return owner.check
                raise AssertionError(path)

            def annotations(self, check_id):
                owner.assertEqual(check_id, 42)
                return owner.annotations

            def job_log(self, job_id):
                owner.assertEqual(job_id, 42)
                return owner.log

        self.check["completed_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.assertEqual(verified_candidate(Client(), 123)["image"], IMAGE)
        self.annotations.clear()
        with self.assertRaises(ValueError):
            verified_candidate(Client(), 123)
