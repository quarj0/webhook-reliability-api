import hashlib
import io
import json
import unittest
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from production_candidate_admission import (
    ARTIFACT_STEP,
    BUILD_STEP,
    GO_BUILD_STEP,
    GO_HASH_MARKER,
    GO_R2_STEP,
    R2_STEP,
    RECEIPT_HASH_MARKER,
    RECEIPT_NAME,
    REPOSITORY,
    REQUIRED_STEPS,
    WORKFLOW_ID,
    admit_candidate,
    admit_go_r2_candidate,
    admit_r2_candidate,
    select_receipt_transport,
)
from production_receipt_r2 import BUCKET, ReleaseBucket, object_key
from verify_production_candidate import (
    GitHub,
    verified_candidate,
    verified_go_candidate,
    verified_runtime_candidate,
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


class R2ReceiptTests(unittest.TestCase):
    def setUp(self):
        old = CandidateAdmissionTests()
        old.setUp()
        self.run = old.run
        self.jobs = [{
            **old.jobs[0],
            "id": 42,
            "run_attempt": 2,
            "completed_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "check_run_url": f"https://api.github.com/repos/{REPOSITORY}/check-runs/42",
            "steps": [
                {"name": BUILD_STEP, "status": "completed", "conclusion": "success"},
                {"name": R2_STEP, "status": "completed", "conclusion": "success"},
                {"name": ARTIFACT_STEP, "status": "completed", "conclusion": "skipped"},
            ],
        }]
        self.payload = json.dumps(old.receipt).encode()
        self.log = (
            b"2026-12-09T20:50:37.8054388Z " + RECEIPT_HASH_MARKER
            + hashlib.sha256(self.payload).hexdigest().encode() + b"\n"
        )

    def admit(self):
        return admit_r2_candidate(
            main_revision=REVISION, run=self.run, jobs=self.jobs, data=self.payload, log=self.log,
        )

    def test_accepts_exact_bytes_from_r2_with_independent_job_checksum(self):
        self.assertEqual(self.admit(), IMAGE)
        self.payload += b" "
        with self.assertRaisesRegex(ValueError, "checksum"):
            self.admit()

    def test_denies_duplicate_log_and_wrong_attempt(self):
        log = self.log
        self.log *= 2
        with self.assertRaisesRegex(ValueError, "checksum"):
            self.admit()
        self.log = log
        self.jobs[0]["run_attempt"] = 1
        with self.assertRaisesRegex(ValueError, "exact run attempt"):
            self.admit()

    def test_denies_both_transports_or_neither(self):
        for conclusion in ("success", "skipped"):
            for s in self.jobs[0]["steps"][1:]:
                s["conclusion"] = conclusion
            with self.assertRaises(ValueError):
                select_receipt_transport(main_revision=REVISION, run=self.run, jobs=self.jobs)

    def test_adapter_never_falls_back_if_r2_evidence_is_missing(self):
        owner = self

        class Client:
            def metadata(self, path):
                if path == "/git/ref/heads/main":
                    return {"ref": "refs/heads/main", "object": {
                        "type": "commit", "sha": REVISION,
                    }}
                if path == "/actions/runs/123":
                    return owner.run
                if path == "/actions/runs/123/attempts/2/jobs?per_page=100":
                    return {"total_count": 1, "jobs": owner.jobs}
                raise AssertionError(path)

            def job_log(self, job_id):
                owner.assertEqual(job_id, 42)
                return owner.log

        class Bucket:
            def read(self, revision, run_id, attempt):
                owner.assertEqual((revision, run_id, attempt), (REVISION, 123, 2))
                return owner.payload

        self.assertEqual(verified_candidate(Client(), 123, Bucket())["image"], IMAGE)
        self.log = b"no receipt checksum"
        with self.assertRaisesRegex(ValueError, "checksum"):
            verified_candidate(Client(), 123, Bucket())

    def test_rejects_diagnostic_bucket_and_untrusted_endpoint(self):
        valid = "https://" + "a" * 32 + ".r2.cloudflarestorage.com"
        for endpoint, bucket in (
            (valid, "hookstride-ci-artifacts"),
            (valid + ".example.com", BUCKET),
        ):
            with self.assertRaises(ValueError):
                ReleaseBucket(endpoint, bucket, "a" * 32, "b" * 64, "READ")

    def test_read_and_publish_are_scoped_and_do_not_overwrite(self):
        endpoint = "https://" + "a" * 32 + ".r2.cloudflarestorage.com"
        reader = ReleaseBucket(endpoint, BUCKET, "a" * 32, "b" * 64, "READ")
        writer = ReleaseBucket(endpoint, BUCKET, "c" * 32, "d" * 64, "WRITE")
        with self.assertRaises(ValueError):
            reader.publish(REVISION, 123, 2, self.payload)
        with self.assertRaises(ValueError):
            writer.read(REVISION, 123, 2)

        def aws(args, **kwargs):
            self.assertIn("--range", args)
            self.assertEqual(kwargs["env"]["AWS_ACCESS_KEY_ID"], "a" * 32)
            Path(args[-1]).write_bytes(self.payload)

        with patch("production_receipt_r2.subprocess.run", side_effect=aws):
            self.assertEqual(reader.read(REVISION, 123, 2), self.payload)
        with patch("production_receipt_r2.subprocess.run") as call:
            writer.publish(REVISION, 123, 2, self.payload)
            self.assertIn("--if-none-match", call.call_args.args[0])
            self.assertIn("*", call.call_args.args[0])

    def test_refuses_expired_and_future_receipts(self):
        for value in ("2000-01-01T00:00:00Z", "2999-01-01T00:00:00Z"):
            self.jobs[0]["completed_at"] = value
            with self.assertRaisesRegex(ValueError, "expired or is future-dated"):
                self.admit()


class GoReceiptTests(unittest.TestCase):
    def setUp(self):
        old = R2ReceiptTests()
        old.setUp()
        self.run, self.jobs = old.run, old.jobs
        self.jobs[0]["steps"].extend(
            {"name": name, "status": "completed", "conclusion": "success"}
            for name in (GO_BUILD_STEP, GO_R2_STEP)
        )
        self.receipt = {
            "schema_version": 1, "kind": "go-runtime-image-set",
            "repository": REPOSITORY, "branch": "main", "revision": REVISION,
            "run_id": 123, "run_attempt": 2,
            "images": {
                "go": "ghcr.io/quarj0/hookstride-production-go@sha256:" + "a" * 64,
                "go_egress": "ghcr.io/quarj0/hookstride-production-go-egress@sha256:" + "b" * 64,
            },
        }

    def admit(self, payload=None, log=None):
        if payload is None:
            payload = json.dumps(self.receipt).encode()
        if log is None:
            log = GO_HASH_MARKER + hashlib.sha256(payload).hexdigest().encode() + b"\n"
        return admit_go_r2_candidate(
            main_revision=REVISION, run=self.run, jobs=self.jobs, data=payload, log=log,
        )

    def test_accepts_complete_exact_image_set(self):
        self.assertEqual(self.admit(), self.receipt["images"])

    def test_rejects_untrusted_images_and_missing_roles(self):
        original = self.receipt["images"].copy()
        for images in (
            {"go": original["go"]},
            {**original, "go": original["go"].replace("production", "staging")},
            {**original, "go": original["go_egress"]},
            {**original, "go_egress": "ghcr.io/quarj0/hookstride-production-go-egress:latest"},
        ):
            self.receipt["images"] = images
            with self.subTest(images=images), self.assertRaises(ValueError):
                self.admit()

    def test_rejects_missing_rehearsal_wrong_attempt_and_tampered_bytes(self):
        self.jobs[0]["steps"][-2]["conclusion"] = "skipped"
        with self.assertRaises(ValueError):
            self.admit()
        self.jobs[0]["steps"][-2]["conclusion"] = "success"
        self.receipt["run_attempt"] = 1
        with self.assertRaises(ValueError):
            self.admit()
        self.receipt["run_attempt"] = 2
        data = json.dumps(self.receipt).encode()
        checksum = GO_HASH_MARKER + hashlib.sha256(data).hexdigest().encode() + b"\n"
        with self.assertRaises(ValueError):
            self.admit(data + b" ", checksum)
        with self.assertRaises(ValueError):
            self.admit(data, checksum * 2)
        with self.assertRaises(ValueError):
            self.admit(data, checksum.replace(GO_HASH_MARKER, RECEIPT_HASH_MARKER))


    def test_go_bucket_key_is_independent_of_legacy_receipt(self):
        legacy = object_key(REVISION, 123, 2)
        go_key = object_key(REVISION, 123, 2, kind="go")
        self.assertTrue(legacy.endswith("/candidate.json"))
        self.assertEqual(go_key, legacy.removesuffix("candidate.json") + "go-images.json")
        with self.assertRaises(ValueError):
            object_key(REVISION, 123, 2, kind="../candidate")

    def test_go_host_verifier_rechecks_main_and_uses_only_go_receipt(self):
        owner = self
        data = json.dumps(self.receipt).encode()

        class Client:
            revision = REVISION

            def metadata(self, path):
                if path == "/git/ref/heads/main":
                    return {"ref": "refs/heads/main", "object": {
                        "type": "commit", "sha": self.revision,
                    }}
                if path == "/actions/runs/123":
                    return owner.run
                if path == "/actions/runs/123/attempts/2/jobs?per_page=100":
                    return {"total_count": 1, "jobs": owner.jobs}
                raise AssertionError(path)

            def job_log(self, job_id):
                owner.assertEqual(job_id, 42)
                return GO_HASH_MARKER + hashlib.sha256(data).hexdigest().encode() + b"\n"

        class Bucket:
            def read(self, revision, run_id, attempt, *, kind):
                owner.assertEqual((revision, run_id, attempt, kind), (REVISION, 123, 2, "go"))
                return data

        client = Client()
        self.assertEqual(
            verified_go_candidate(client, 123, Bucket())["images"], self.receipt["images"],
        )
        original = client.job_log

        def moved(job_id):
            client.revision = "c" * 40
            return original(job_id)

        client.job_log = moved
        with self.assertRaisesRegex(ValueError, "Main moved"):
            verified_go_candidate(client, 123, Bucket())


    def test_full_runtime_verifier_requires_both_receipts_from_one_attempt(self):
        owner = self
        django = R2ReceiptTests()
        django.setUp()
        go_data = json.dumps(self.receipt).encode()
        log = django.log + GO_HASH_MARKER + hashlib.sha256(go_data).hexdigest().encode() + b"\n"

        class Client:
            revision = REVISION

            def metadata(self, path):
                if path == "/git/ref/heads/main":
                    return {"ref": "refs/heads/main", "object": {
                        "type": "commit", "sha": self.revision,
                    }}
                if path == "/actions/runs/123":
                    return owner.run
                if path == "/actions/runs/123/attempts/2/jobs?per_page=100":
                    return {"total_count": 1, "jobs": owner.jobs}
                raise AssertionError(path)

            def job_log(self, job_id):
                owner.assertEqual(job_id, 42)
                return log

        class Bucket:
            def read(self, revision, run_id, attempt, *, kind="django"):
                owner.assertEqual((revision, run_id, attempt), (REVISION, 123, 2))
                return django.payload if kind == "django" else go_data

        client = Client()
        result = verified_runtime_candidate(client, 123, Bucket())
        self.assertEqual(result["images"], {"django": IMAGE, **self.receipt["images"]})
        self.assertEqual(result["image"], IMAGE)
        self.jobs[0]["steps"][-1]["conclusion"] = "skipped"
        with self.assertRaises(ValueError):
            verified_runtime_candidate(client, 123, Bucket())
        self.jobs[0]["steps"][-1]["conclusion"] = "success"

        class ChangedBucket(Bucket):
            def read(self, revision, run_id, attempt, *, kind="django"):
                if kind == "go":
                    client.revision = "c" * 40
                return super().read(revision, run_id, attempt, kind=kind)

        with self.assertRaisesRegex(ValueError, "Main moved"):
            verified_runtime_candidate(client, 123, ChangedBucket())
