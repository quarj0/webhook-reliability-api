import hashlib
import json
import multiprocessing
import os
import signal
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

from production_candidate_admission import (
    BUILD_STEP,
    R2_STEP,
    RECEIPT_HASH_MARKER,
    REPOSITORY,
    WORKFLOW_ID,
)
from production_deploy_host import ProductionHost, discover_release
from production_deploy_orchestration import RolloutResult, run_once
from production_route_transaction import encode, identify, writer_lease

OLD, NEW = "a" * 40, "b" * 40
OLD_SLOT = f"hookstride-prod-private-api-{OLD[:7]}"
NEW_SLOT = f"hookstride-prod-private-candidate-{NEW[:7]}"
IMAGE = "ghcr.io/quarj0/hookstride-production-django@sha256:" + "d" * 64


class ReleaseEvidence:
    def __init__(self):
        self.ref = {"ref": "refs/heads/main", "object": {"type": "commit", "sha": NEW}}
        self.run = {
            "id": 23, "workflow_id": WORKFLOW_ID, "path": ".github/workflows/ci.yml",
            "head_branch": "main", "event": "push", "head_sha": NEW, "run_attempt": 2,
            "status": "completed", "conclusion": "success",
            "repository": {"full_name": REPOSITORY}, "head_repository": {"full_name": REPOSITORY},
        }
        self.job = {
            "name": "docker", "id": 24, "run_id": 23, "run_attempt": 2, "head_sha": NEW,
            "status": "completed", "conclusion": "success",
            "check_run_url": f"https://api.github.com/repos/{REPOSITORY}/check-runs/24",
            "completed_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "steps": [{"name": step, "status": "completed", "conclusion": "success"}
                      for step in (BUILD_STEP, R2_STEP)],
        }
        self.payload = json.dumps({
            "schema_version": 1, "repository": REPOSITORY, "branch": "main", "revision": NEW,
            "run_id": 23, "run_attempt": 2, "image": IMAGE,
        }).encode()

    def metadata(self, path):
        if path == "/git/ref/heads/main":
            return self.ref
        if path == "/actions/runs/23":
            return self.run
        if path.startswith(f"/actions/workflows/{WORKFLOW_ID}/runs?head_sha={NEW}&branch=main"):
            return {"total_count": 1, "workflow_runs": [self.run]}
        if path == "/actions/runs/23/attempts/2/jobs?per_page=100":
            return {"total_count": 1, "jobs": [self.job]}
        if path == f"/compare/{OLD}...{NEW}?per_page=1":
            return {"status": "ahead", "behind_by": 0, "base_commit": {"sha": OLD},
                    "merge_base_commit": {"sha": OLD},
                    "files": [{"filename": "config/urls.py", "status": "modified"}]}
        raise AssertionError(path)

    def job_log(self, job_id):
        if job_id != 24:
            raise AssertionError(job_id)
        return RECEIPT_HASH_MARKER + hashlib.sha256(self.payload).hexdigest().encode() + b"\n"

    def read(self, revision, run_id, attempt):
        if (revision, run_id, attempt) != (NEW, 23, 2):
            raise AssertionError("Controller requested a different receipt")
        return self.payload


class HostRehearsals(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.evidence = ReleaseEvidence()
        self.host = ProductionHost(self.evidence)
        self.host.route = root / "proxy" / "route.yaml"
        self.host.journal = root / "pending-managed-rollout"
        self.host.route.parent.mkdir()
        self.original = encode(OLD_SLOT).replace(b"\n", b"\r\n")
        self.host.route.write_bytes(self.original)
        self.lock = root / "operator.lock"
        self.probes = []
        self.interrupt = False
        slots = {OLD_SLOT: OLD, NEW_SLOT: NEW}

        def probe(origin, path, status, expected):
            actual = identify(self.host.route.read_bytes())
            if self.interrupt and actual == NEW_SLOT:
                os.kill(os.getpid(), signal.SIGKILL)
            self.probes.append((origin, path, status, expected))
            return slots[actual].startswith(expected)

        self.enterContext(patch("production_deploy_shadow.ShadowHost.lock", side_effect=lambda:
                                writer_lease(self.host.route, self.lock)))
        self.enterContext(patch("production_deploy_shadow._active_revision", side_effect=slots.get))
        self.enterContext(patch("production_deploy_host._active_revision", side_effect=slots.get))
        self.enterContext(patch("production_deploy_shadow._probe", side_effect=probe))
        self.enterContext(patch("production_deploy_host.time.sleep"))
        self.enterContext(patch("verify_production_candidate.ReleaseBucket.from_env",
                                return_value=self.evidence))
        self.stage = self.enterContext(patch("production_deploy_host.stage_private"))
        self.enterContext(patch("production_deploy_host.compatible", return_value=True))

    def run_release(self):
        return run_once(self.host, self.evidence, discover_release, apply=True)

    def test_rehearses_r2_to_cutover_under_operator_lock(self):
        with writer_lease(self.host.route, self.lock), self.assertRaises(BlockingIOError):
            self.run_release()
        self.stage.assert_not_called()
        self.assertEqual(self.run_release(), RolloutResult("switched", NEW))
        self.assertEqual(identify(self.host.route.read_bytes()), NEW_SLOT)
        candidate = self.stage.call_args.args[1]
        self.assertEqual((candidate["revision"], candidate["image"]), (NEW, IMAGE))
        self.assertFalse(self.host.journal.exists())
        receipt = self.host._receipt("committed", NEW_SLOT)
        self.assertEqual((receipt / "before.json").read_bytes(), self.original)
        for origin in (True, False):
            for path, status in (("/ready/", 200), ("/api/v1/events/", 401)):
                self.assertGreaterEqual(self.probes.count((origin, path, status, NEW[:7])), 2)

    def test_rehearses_sigkill_after_route_write_and_recovers_without_network(self):
        self.interrupt = True
        process = multiprocessing.get_context("fork").Process(target=self.run_release)
        process.start()
        process.join(10)
        if process.is_alive():
            process.kill()
            process.join()
            self.fail("Isolated rollout did not reach the interruption point")
        self.assertEqual(process.exitcode, -signal.SIGKILL)
        self.assertEqual(identify(self.host.route.read_bytes()), NEW_SLOT)
        self.assertFalse((self.host.journal / "committed").exists())
        self.interrupt = False
        self.host.github = None
        with self.host.lock():
            self.assertEqual(self.host.reconcile(apply=True), "rolled-back")
        self.assertEqual(self.host.route.read_bytes(), self.original)
        self.assertFalse(self.host.journal.exists())
        self.assertTrue((self.host._receipt("rolled-back", NEW_SLOT) / "rolled-back").exists())
        with self.assertRaisesRegex(RuntimeError, "terminal rollout receipt"):
            self.run_release()
        self.stage.assert_not_called()

    def test_changed_main_at_switch_never_publishes_the_journal(self):
        with (patch("production_deploy_host.main_revision", return_value="c" * 40),
              self.assertRaisesRegex(RuntimeError, "identity changed")):
            self.run_release()
        self.assertEqual(self.host.route.read_bytes(), self.original)
        self.assertFalse(self.host.journal.exists())
