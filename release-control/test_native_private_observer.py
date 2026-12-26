import base64
import copy
import io
import unittest
import zipfile
from datetime import UTC, datetime
from unittest.mock import patch

import native_private_observer as v

BASE = "/repos/" + v.REPO
PUBLIC = "/repos/" + v.SOURCE_REPO
RUN = BASE + "/actions/runs/10"
ATTEMPT = RUN + "/attempts/2"
JOB = BASE + "/actions/jobs/20"
ART = BASE + "/actions/artifacts/30"
SOURCE = "1" * 40
CONTROL = "2" * 40
TOOLS = "3" * 40
NOW = datetime(2026, 12, 26, 13, 5, tzinfo=UTC)
BEGIN = "2026-12-26T13:00:00Z"
END = "2026-12-26T13:02:00Z"
EVIDENCE = {
    "schema_version": 1,
    "kind": "private-bridge-native-observation-v1",
    "repository": v.REPO,
    "workflow": v.WORKFLOW,
    "control_revision": CONTROL,
    "source_revision": SOURCE,
    "tools_revision": TOOLS,
    "run_id": 10,
    "run_attempt": 2,
    "mode": "metadata",
    "inventory": {
        "package": v.PACKAGE,
        "visibility": "private",
        "repository": v.REPO,
        "versions": [
            {
                "id": 1847611225,
                "name": "sha256:80a9c2aa41d1f4b8e3731fe5dcc3352b3e1d9338eeb8786247cf236474888af8",
                "tags": [],
            },
            {
                "id": 1847611226,
                "name": "sha256:5243dac905c05c74da72a817f3f18d58a05542bbf06d5c5a569607c89b8bc8bd",
                "tags": ["initialize-1798282828-142006808890745652267951"],
            },
        ],
    },
    "anonymous_denied": True,
    "acl_reviewed": False,
    "observed_at": "2026-12-26T13:01:00Z",
    "bridge_proof": None,
    "deployment_authorized": False,
}


class Fake:
    def __init__(self, evidence=None, raw=None, filename="evidence.json", second=False):
        raw = raw if raw is not None else v.canonical(evidence or EVIDENCE)
        self.workflow = b"name: exact-reviewed-test-fixture"
        w = {"id": 5, "path": v.WORKFLOW, "state": "active"}
        repo = {
            "id": 6,
            "full_name": v.REPO,
            "private": True,
            "fork": False,
            "default_branch": "main",
        }
        actor = {"login": "quarj0"}
        native = {
            "id": 10,
            "run_attempt": 2,
            "workflow_id": 5,
            "path": v.WORKFLOW + "@main",
            "head_sha": CONTROL,
            "head_branch": "main",
            "event": "workflow_dispatch",
            "status": "completed",
            "conclusion": "success",
            "actor": actor,
            "triggering_actor": actor,
            "repository": repo,
            "head_repository": repo,
            "run_started_at": BEGIN,
            "updated_at": END,
        }
        job = {
            "id": 20,
            "run_id": 10,
            "run_attempt": 2,
            "head_sha": CONTROL,
            "head_branch": "main",
            "name": v.JOB,
            "status": "completed",
            "conclusion": "success",
            "labels": ["ubuntu-latest"],
            "started_at": BEGIN,
            "completed_at": END,
        }
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(filename, raw)
            if second:
                archive.writestr("other", b"not expected")
        blob = buf.getvalue()
        artifact = {
            "id": 30,
            "name": "private-bridge-observer-10-2",
            "size_in_bytes": len(blob),
            "expired": False,
            "digest": "sha256:" + v.sha(blob),
            "created_at": END,
            "expires_at": "2026-12-27T13:00:00Z",
            "workflow_run": {
                "id": 10,
                "repository_id": 6,
                "head_repository_id": 6,
                "head_branch": "main",
                "head_sha": CONTROL,
            },
        }
        self.docs = {
            "/user": actor,
            BASE: repo,
            PUBLIC: {
                "id": 7,
                "full_name": v.SOURCE_REPO,
                "private": False,
                "fork": False,
                "default_branch": "main",
            },
            BASE + "/git/ref/heads/main": {"object": {"sha": CONTROL}},
            PUBLIC + "/git/ref/heads/main": {"object": {"sha": SOURCE}},
            PUBLIC + "/commits/" + TOOLS: {"sha": TOOLS},
            BASE + "/contents/" + v.WORKFLOW + "?ref=" + CONTROL: {
                "path": v.WORKFLOW,
                "type": "file",
                "encoding": "base64",
                "content": base64.b64encode(self.workflow).decode(),
            },
            BASE + "/actions/workflows/private-bridge-observer.yml": w,
            RUN: copy.deepcopy(native),
            ATTEMPT: copy.deepcopy(native),
            ATTEMPT + "/jobs?per_page=100": {"total_count": 1, "jobs": [copy.deepcopy(job)]},
            JOB: job,
            RUN + "/artifacts?per_page=100": {
                "total_count": 1,
                "artifacts": [copy.deepcopy(artifact)],
            },
            ART: artifact,
        }
        self.blobs = {
            ART + "/zip": blob,
            JOB + "/logs": (
                f"{BEGIN} Hookstride private bridge observer evidence SHA256: {v.sha(raw)}\n"
            ).encode(),
        }

    def doc(self, path):
        return copy.deepcopy(self.docs[path])

    def read(self, path, maximum):
        return self.blobs[path]


def verify(fake, **changes):
    args = dict(
        run=10,
        attempt=2,
        job=20,
        artifact=30,
        source=SOURCE,
        control=CONTROL,
        tools=TOOLS,
        workflow_sha256=v.sha(fake.workflow),
        actor="quarj0",
        mode="metadata",
        now=NOW,
    )
    args.update(changes)
    return v.verify(fake, **args)


class NativeVerification(unittest.TestCase):
    def test_success_unsigned_receipt(self):
        result = verify(Fake())
        self.assertEqual(result["verified_evidence"], EVIDENCE)
        self.assertTrue(result["manual_acl_review_required"])
        self.assertTrue(result["independent_local_signature_required"])
        self.assertFalse(result["publication_authorized"])
        self.assertFalse(result["deployment_authorized"])

    def test_ref_actor_attempt_job_and_artifact_changes(self):
        mutations = [
            (BASE, "private", False),
            (BASE + "/git/ref/heads/main", "object", {"sha": "4" * 40}),
            (PUBLIC + "/git/ref/heads/main", "object", {"sha": "4" * 40}),
            (RUN, "run_attempt", 3),
            (RUN, "actor", {"login": "another"}),
            (RUN, "triggering_actor", {"login": "another"}),
            (RUN, "event", "push"),
            (ATTEMPT, "head_sha", "4" * 40),
            (ATTEMPT, "referenced_workflows", [{"path": "unexpected"}]),
            (ATTEMPT, "path", v.WORKFLOW + "@other"),
            (JOB, "labels", ["self-hosted"]),
            (JOB, "status", "queued"),
            (ART, "expired", True),
            (ART, "digest", "sha256:" + "a" * 64),
            (ART, "name", "wrong"),
            (ART, "workflow_run", {"id": 99}),
        ]
        for path, field, replacement in mutations:
            with self.subTest(path=path, field=field):
                fake = Fake()
                fake.docs[path][field] = replacement
                with self.assertRaises((ValueError, KeyError)):
                    verify(fake)

    def test_log_and_archive_rejections(self):
        for path, value in [(JOB + "/logs", b"not a native marker"), (ART + "/zip", b"not zip")]:
            fake = Fake()
            fake.blobs[path] = value
            with self.assertRaises(ValueError):
                verify(fake)
        fake = Fake()
        fake.blobs[JOB + "/logs"] *= 2
        with self.assertRaises(ValueError):
            verify(fake)
        for fake in [
            Fake(filename="../evidence.json"),
            Fake(second=True),
            Fake(raw=b" " + v.canonical(EVIDENCE)),
        ]:
            with self.assertRaises(ValueError):
                verify(fake)

    def test_evidence_not_authority(self):
        for field, value in [
            ("run_id", True),
            ("run_attempt", 3),
            ("acl_reviewed", True),
            ("deployment_authorized", True),
            ("anonymous_denied", False),
            ("source_revision", "4" * 40),
            ("tools_revision", "4" * 40),
            ("observed_at", "2025-01-01T00:00:00Z"),
            ("bridge_proof", {}),
        ]:
            fake = Fake({**EVIDENCE, field: value})
            with self.subTest(field=field), self.assertRaises(ValueError):
                verify(fake)
        with self.assertRaises(ValueError):
            verify(Fake(), mode="bridge-proof")

    def test_workflow_pin_and_no_ambiguous_artifacts(self):
        with self.assertRaises(ValueError):
            verify(Fake(), workflow_sha256="a" * 64)
        fake = Fake()
        items = fake.docs[RUN + "/artifacts?per_page=100"]
        items["total_count"] = 2
        items["artifacts"].append(copy.deepcopy(items["artifacts"][0]))
        with self.assertRaises(ValueError):
            verify(fake)

    def test_bridge_requires_expected_digest_tag_and_protected_proof(self):
        manifest = "sha256:" + "d" * 64
        tag = "owner-bridge-1798282828-123456789012345678901234"
        base = ["sha256:" + str(i) * 64 for i in range(1, 8)]
        bridge = [*base, "sha256:" + "8" * 64, "sha256:" + "9" * 64]
        proof = {
            "kind": "bridge-only-private-registry-and-runtime-review-only",
            "manifest": manifest,
            "config": v.CONFIG,
            "base_config": v.BASE_CONFIG,
            "base_diff_ids": base,
            "bridge_diff_ids": bridge,
            "roundtrip": {
                "kind": "legacy-bridge-registry-roundtrip-only",
                "deployment_authorized": False,
                "base": v.BASE_IMAGE,
                "bridge_manifest_digest": manifest,
                "bridge_config_id": v.CONFIG,
                "recipe_revision": v.RECIPE_REVISION,
                "recipe_sha256": v.RECIPE_SHA256,
                "layer_count": 9,
            },
            "protected_pre_post_runtime": True,
            "old_base_registry_access": False,
            "deployment_authorized": False,
        }
        doc = copy.deepcopy(EVIDENCE)
        doc["mode"] = "bridge-proof"
        doc["bridge_proof"] = proof
        doc["inventory"]["versions"].append({"id": 1847611227, "name": manifest, "tags": [tag]})
        kwargs = dict(mode="bridge-proof", expected_manifest=manifest, expected_tag=tag)
        # Synthetic diff IDs cannot satisfy real historical SHA. This fixture
        # supplies a fake pin only to exercise the actual schema/order logic.
        with patch.object(v, "BASE_DIFF_HASH", v.sha(v.canonical(base) + b"\n")):
            got = verify(Fake(doc), **kwargs)
            self.assertEqual(got["native_observer_identity"], "github-actions:" + v.REPO)
            for field, value in [
                ("old_base_registry_access", True),
                ("protected_pre_post_runtime", False),
                ("base_diff_ids", list(reversed(base))),
                ("config", manifest),
                ("deployment_authorized", True),
            ]:
                invalid = copy.deepcopy(doc)
                invalid["bridge_proof"][field] = value
                with self.subTest(field=field), self.assertRaises(ValueError):
                    verify(Fake(invalid), **kwargs)
            with self.assertRaises(ValueError):
                verify(Fake(doc), **{**kwargs, "expected_manifest": "sha256:" + "e" * 64})
        with self.assertRaises(ValueError):
            verify(Fake(doc), **kwargs)  # actual historical hash must match

    def test_fresh_and_drift(self):
        with self.assertRaises(ValueError):
            verify(Fake(), now=datetime(2026, 12, 26, 14, 0, tzinfo=UTC))
        fake = Fake()
        original = fake.doc
        times = 0

        def drift(path):
            nonlocal times
            result = original(path)
            if path == BASE + "/git/ref/heads/main":
                times += 1
                if times == 2:
                    result["object"]["sha"] = "9" * 40
            return result

        fake.doc = drift
        with self.assertRaises(ValueError):
            verify(fake)


if __name__ == "__main__":
    unittest.main()
