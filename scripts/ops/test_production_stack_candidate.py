"""A stack is admitted as one immutable CI identity, never partial receipts."""

import unittest
from unittest.mock import Mock, patch

from production_candidate_admission import REPOSITORY, WORKFLOW_ID
from production_stack_candidate import discover_stack

MAIN = "a" * 40
DEPLOYED = "b" * 40
DJANGO = "ghcr.io/quarj0/hookstride-production-django@sha256:" + "c" * 64
GO = "ghcr.io/quarj0/hookstride-production-go@sha256:" + "d" * 64
EGRESS = "ghcr.io/quarj0/hookstride-production-go-egress@sha256:" + "e" * 64


def ref(sha=MAIN):
    return {"ref": "refs/heads/main", "object": {"sha": sha, "type": "commit"}}


def run(identifier=20, attempt=1, status="completed", conclusion="success"):
    return {
        "id": identifier, "workflow_id": WORKFLOW_ID,
        "path": ".github/workflows/ci.yml", "head_sha": MAIN,
        "head_branch": "main", "event": "push", "status": status,
        "conclusion": conclusion, "run_attempt": attempt,
        "repository": {"full_name": REPOSITORY},
        "head_repository": {"full_name": REPOSITORY},
    }


def page(*runs):
    return {"workflow_runs": list(runs), "total_count": len(runs)}


class StackAdmissionTests(unittest.TestCase):
    def setUp(self):
        self.client = Mock()
        self.bucket = Mock()
        self.django = {
            "revision": MAIN, "run_id": 20, "run_attempt": 1, "image": DJANGO,
        }
        self.go = {
            "revision": MAIN, "run_id": 20, "run_attempt": 1,
            "images": {"go": GO, "go_egress": EGRESS},
        }

    def select(self, first=None, last=None, end=MAIN, deployed=DEPLOYED):
        first = page(run()) if first is None else first
        last = first if last is None else last
        self.client.metadata.side_effect = [ref(), first, last, ref(end)]
        with (
            patch("production_stack_candidate.verified_candidate", return_value=self.django) as django,
            patch("production_stack_candidate.verified_go_candidate", return_value=self.go) as go,
        ):
            result = discover_stack(self.client, deployed, self.bucket)
            if result["status"] == "verified":
                django.assert_called_once_with(self.client, 20, self.bucket, require_r2=True)
                go.assert_called_once_with(self.client, 20, self.bucket)
            else:
                django.assert_not_called()
                go.assert_not_called()
            return result

    def test_complete_runtime_set(self):
        result = self.select()
        self.assertEqual(result["status"], "verified")
        self.assertEqual(result["revision"], MAIN)
        self.assertEqual(result["images"], {"django": DJANGO, "go": GO, "go_egress": EGRESS})

    def test_ordinary_successive_deployments_use_same_discovery(self):
        self.assertEqual(self.select(deployed=MAIN)["status"], "current")
        self.assertEqual(self.select(deployed="f" * 40)["status"], "verified")

    def test_receipt_identity_mismatch(self):
        for field, value in (("revision", DEPLOYED), ("run_id", 19), ("run_attempt", 2)):
            with self.subTest(field=field):
                original = self.go[field]
                self.go[field] = value
                with self.assertRaisesRegex(ValueError, "different CI attempts"):
                    self.select()
                self.go[field] = original

    def test_partial_or_mutable_images_are_never_accepted(self):
        for images in (
            {"go": GO},
            {"go": GO, "go_egress": "latest"},
            {"go": GO, "go_egress": EGRESS, "extra": DJANGO},
        ):
            with self.subTest(images=images):
                self.go["images"] = images
                with self.assertRaisesRegex(ValueError, "immutable runtime image set"):
                    self.select()

    def test_main_or_ci_moves_during_pair_verification(self):
        for last, end in ((page(run(attempt=2)), MAIN), (page(run(21)), MAIN), (page(run()), DEPLOYED)):
            with self.subTest(last=last, end=end):
                with self.assertRaisesRegex(ValueError, "changed during selection"):
                    self.select(last=last, end=end)

    def test_newer_failed_or_pending_run_blocks_whole_stack(self):
        self.assertEqual(
            self.select(first=page(run(19), run(status="in_progress", conclusion=None)))["status"],
            "waiting",
        )
        self.assertEqual(
            self.select(first=page(run(19), run(conclusion="failure")))["status"],
            "ci-not-passed",
        )

    def test_missing_go_receipt_is_not_django_only_success(self):
        self.client.metadata.side_effect = [ref(), page(run())]
        with (
            patch("production_stack_candidate.verified_candidate", return_value=self.django),
            patch("production_stack_candidate.verified_go_candidate", side_effect=ValueError("missing")),
            self.assertRaisesRegex(ValueError, "missing"),
        ):
            discover_stack(self.client, DEPLOYED, self.bucket)
