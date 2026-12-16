"""Regression tests for polling exact current-main release evidence."""
import unittest
from unittest.mock import Mock

from discover_production_candidate import discover, discover_runtime
from production_candidate_admission import REPOSITORY, WORKFLOW_ID

MAIN, DEPLOYED = "a" * 40, "b" * 40
IMAGE = "ghcr.io/quarj0/hookstride-production-django@sha256:" + "c" * 64


def ref(sha):
    return {"ref": "refs/heads/main", "object": {"sha": sha, "type": "commit"}}


def run(identifier, status="completed", conclusion="success"):
    return dict(id=identifier, workflow_id=WORKFLOW_ID, path=".github/workflows/ci.yml",
                head_sha=MAIN, head_branch="main", event="push", status=status,
                conclusion=conclusion, run_attempt=1,
                repository={"full_name": REPOSITORY}, head_repository={"full_name": REPOSITORY})


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.client = Mock()
        self.verify = Mock(return_value=dict(revision=MAIN, run_id=20, run_attempt=1, image=IMAGE))

    def configure(self, runs, end=MAIN, count=None):
        result = {"workflow_runs": runs, "total_count": len(runs) if count is None else count}
        self.client.metadata.side_effect = [ref(MAIN), result, result, ref(end)]

    def select(self, deployed=DEPLOYED):
        return discover(self.client, deployed, self.verify)

    def test_already_current_no_ci_or_receipt_fetch(self):
        self.configure([])
        self.assertEqual(self.select(MAIN)["status"], "current")
        self.client.metadata.assert_called_once()
        self.verify.assert_not_called()

    def test_latest_exact_run(self):
        self.configure([run(20), run(19)])
        self.assertEqual(self.select()["image"], IMAGE)
        self.verify.assert_called_once_with(self.client, 20)

    def test_newer_incomplete_run_never_uses_old_success(self):
        self.configure([run(19), run(20, "in_progress", None)])
        self.assertEqual(self.select()["status"], "waiting")
        self.verify.assert_not_called()

    def test_newer_failed_run_never_uses_old_success(self):
        self.configure([run(19), run(20, conclusion="failure")])
        self.assertEqual(self.select()["status"], "ci-not-passed")
        self.verify.assert_not_called()

    def test_no_ci_yet(self):
        self.configure([])
        self.assertEqual(self.select()["status"], "waiting")

    def test_partial_and_duplicate_lists_fail_closed(self):
        for runs, count in [([run(20)], 2), ([run(20), run(20)], 2)]:
            with self.subTest(count=count):
                self.configure(runs, count=count)
                with self.assertRaises(ValueError):
                    self.select()
        self.verify.assert_not_called()

    def test_foreign_or_stale_ci_never_admitted(self):
        for field, value in [("head_repository", {"full_name": "other/repo"}),
                             ("head_sha", DEPLOYED), ("event", "pull_request")]:
            with self.subTest(field=field):
                self.configure([dict(run(20), **{field: value})])
                with self.assertRaises(ValueError):
                    self.select()
        self.verify.assert_not_called()

    def test_main_and_attempt_must_not_change(self):
        self.configure([run(20)], end=DEPLOYED)
        with self.assertRaises(ValueError):
            self.select()
        self.configure([run(20)])
        self.verify.return_value["run_attempt"] = 2
        with self.assertRaises(ValueError):
            self.select()

    def test_qualified_digest_required(self):
        self.configure([run(20)])
        self.verify.return_value["image"] = IMAGE.split("@")[0] + ":latest"
        with self.assertRaises(ValueError):
            self.select()

    def test_newer_run_or_attempt_during_receipt_verification_is_refused(self):
        first = {"workflow_runs": [run(20)], "total_count": 1}
        for latest in [run(21, "queued", None), dict(run(20), run_attempt=2)]:
            with self.subTest(latest=latest):
                self.client.metadata.side_effect = [
                    ref(MAIN), first, {"workflow_runs": [latest], "total_count": 1}, ref(MAIN)
                ]
                with self.assertRaisesRegex(ValueError, "changed during selection"):
                    self.select()


class RuntimeDiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.client = Mock()
        self.django = Mock(return_value=dict(revision=MAIN, run_id=20, run_attempt=1, image=IMAGE))
        self.images = {
            "go": "ghcr.io/quarj0/hookstride-production-go@sha256:" + "d" * 64,
            "go_egress": "ghcr.io/quarj0/hookstride-production-go-egress@sha256:" + "e" * 64,
        }
        self.go = Mock(return_value=dict(revision=MAIN, run_id=20, run_attempt=1,
                                         images=dict(self.images)))

    def configure(self, runs=None, *, after=None, end=MAIN):
        runs = [run(20)] if runs is None else runs
        after = runs if after is None else after
        self.client.metadata.side_effect = [
            ref(MAIN), {"workflow_runs": runs, "total_count": len(runs)},
            {"workflow_runs": after, "total_count": len(after)}, ref(end),
        ]

    def select(self, deployed=DEPLOYED):
        return discover_runtime(self.client, deployed, verify_django=self.django,
                                verify_go=self.go)

    def test_complete_runtime_set_same_attempt(self):
        self.configure()
        self.assertEqual(self.select(), {
            "status": "verified", "revision": MAIN, "run_id": 20, "run_attempt": 1,
            "images": {"django": IMAGE, **self.images},
        })
        self.django.assert_called_once_with(self.client, 20)
        self.go.assert_called_once_with(self.client, 20)

    def test_current_and_unfinished_do_not_fetch_receipts(self):
        self.configure()
        self.assertEqual(self.select(MAIN)["status"], "current")
        for runs, expected in [
            ([], "waiting"),
            ([run(19), run(20, "in_progress", None)], "waiting"),
            ([run(19), run(20, conclusion="failure")], "ci-not-passed"),
        ]:
            self.configure(runs)
            self.assertEqual(self.select()["status"], expected)
        self.django.assert_not_called()
        self.go.assert_not_called()

    def test_missing_receipt_is_not_replaced_with_an_old_image(self):
        self.configure()
        self.go.side_effect = ValueError("No verified Go receipt")
        with self.assertRaisesRegex(ValueError, "No verified Go receipt"):
            self.select()

    def test_mixed_revision_run_attempt_or_boolean_identity_refuses(self):
        original = self.go.return_value.copy()
        for field, wrong in [
            ("revision", DEPLOYED), ("run_id", 19), ("run_attempt", 2),
            ("run_attempt", True),
        ]:
            with self.subTest(field=field, wrong=wrong):
                self.configure()
                self.go.return_value = dict(original, **{field: wrong})
                with self.assertRaisesRegex(ValueError, "disagree"):
                    self.select()

    def test_wrong_registry_missing_role_or_mutable_tag_refuses(self):
        for images in [
            {"go": self.images["go"]},
            {**self.images, "go": "ghcr.io/quarj0/hookstride-production-go:latest"},
            {**self.images, "go_egress": self.images["go"]},
            {**self.images, "extra": IMAGE},
        ]:
            with self.subTest(images=images):
                self.configure()
                self.go.return_value["images"] = images
                with self.assertRaisesRegex(ValueError, "runtime image set"):
                    self.select()

    def test_main_movement_newer_run_and_rerun_refuse(self):
        for kwargs in [
            {"end": DEPLOYED},
            {"after": [run(20), run(21, "queued", None)]},
            {"after": [dict(run(20), run_attempt=2)]},
        ]:
            with self.subTest(kwargs=kwargs):
                self.configure(**kwargs)
                with self.assertRaisesRegex(ValueError, "changed during runtime selection"):
                    self.select()
