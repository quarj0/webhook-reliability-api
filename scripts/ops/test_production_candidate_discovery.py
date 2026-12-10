"""Regression tests for polling exact current-main release evidence."""
import unittest
from unittest.mock import Mock

from discover_production_candidate import discover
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
