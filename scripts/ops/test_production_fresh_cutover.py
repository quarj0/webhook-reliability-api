"""Review-only coordinator state-machine tests. No host/database mutations."""
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from production_fresh_cutover import Journal, apply, fingerprint, recover, validate


def plan():
    return {
        "old_revision":"a"*40, "old_slot":"hookstride-prod-private-candidate-"+"a"*7,
        "old_config":"sha256:"+"b"*64,
        "old_database":"hookstride_legacy_fixture", "old_database_oid":16001,
        "new_database":"hookstride_production_fixture", "new_database_oid":16002,
        "database_server_pin":"c"*64, "new_target":"00000000-0000-4000-8000-000000000001",
        "candidate_revision":"d"*40, "new_slot":"hookstride-prod-private-candidate-"+"d"*7,
        "run_id":1, "run_attempt":1,
        "images":{
            "django":"ghcr.io/quarj0/hookstride-production-django@sha256:"+"1"*64,
            "go":"ghcr.io/quarj0/hookstride-production-go@sha256:"+"2"*64,
            "go_egress":"ghcr.io/quarj0/hookstride-production-go-egress@sha256:"+"3"*64,
        },
        "candidate_receipt_sha256":"e"*64, "old_backup_sha256":"f"*64,
        "restore_proof_sha256":"0"*64, "empty_schema_proof_sha256":"1"*64,
        "restricted_runtime_proof_sha256":"2"*64, "route_plan_sha256":"3"*64,
        "legacy_quiescence_proof_sha256":"4"*64,
        "distinct_database_preflight_sha256":"5"*64,
    }


class FixtureHost:
    """Explicit simulator of adapter invariants, never a real host."""

    def __init__(self, journal, *, fail=None, refuse=None):
        self.journal=journal
        self.fail=fail
        self.refuse=refuse
        self.events=[]
        self.locked=False
        self.maintenance=False
        self.old_writers=True
        self.new_writers=False
        self.new_route=False
        self.new_writable=False

    @contextmanager
    def lock(self):
        assert not self.locked
        self.locked=True
        try:
            yield
        finally:
            self.locked=False

    def _step(self, name):
        assert self.locked
        self.events.append(name)
        if self.fail==name:
            raise RuntimeError(name)
        return name!=self.refuse

    def require_recovery_fence(self, _):

        return self._step("require_recovery_fence")
    def verify_prepared(self, _):
        return self._step("verify_prepared")
    def verify_no_customer_obligations(self, _):
        return self._step("verify_no_customer_obligations")
    def verify_new_write_fence(self, _):
        return self._step("verify_new_write_fence") and not self.new_writable

    def enter_retryable_maintenance(self, _):
        if not self._step("enter_retryable_maintenance"):
            return False
        self.maintenance=True
        return True

    def drain_and_stop_legacy_writers(self, _):
        assert self.maintenance
        if not self._step("drain_and_stop_legacy_writers"):
            return False
        self.old_writers=False
        return True

    def verify_old_writers_stopped(self, _):
        return self._step("verify_old_writers_stopped") and not self.old_writers

    def verify_old_database_unchanged(self, _):
        return self._step("verify_old_database_unchanged")

    def verify_new_private_runtime(self, _):
        return self._step("verify_new_private_runtime") and self.maintenance

    def verify_current_candidate_receipt(self, _):
        return self._step("verify_current_candidate_receipt")

    def switch_new_route_while_fenced(self, _):
        assert self.maintenance and not self.old_writers and not self.new_writable
        if not self._step("switch_new_route_while_fenced"):
            return False
        self.new_route=True
        return True

    def verify_new_route_and_database(self, _):
        return self._step("verify_new_route_and_database") and self.new_route

    def ensure_new_writers_only(self, _):
        assert not self.old_writers and self.new_route
        assert self.journal.read()["state"]=="committed"
        if not self._step("ensure_new_writers_only"):
            return False
        self.new_writers=True
        return True

    def open_new_route(self, _):
        assert self.journal.read()["state"]=="committed"
        assert self.new_writers and not self.old_writers and self.new_route
        if not self._step("open_new_route"):
            return False
        self.maintenance=False
        self.new_writable=True
        return True

    def verify_new_public_health(self, _):
        return self._step("verify_new_public_health") and self.new_writable

    def fence_new_writes_for_forward_recovery(self, _):
        assert self.journal.read()["state"]=="committed"
        if not self._step("fence_new_writes_for_forward_recovery"):
            return False
        self.maintenance=True
        self.new_writable=False
        return True

    def fence_old_writes_for_rollback(self, _):
        if not self._step("fence_old_writes_for_rollback"):
            return False
        self.old_writers=False
        self.maintenance=True
        return True

    def verify_old_rollback_route(self, _):
        return self._step("verify_old_rollback_route") and not self.new_route and not self.new_writable

    def restore_old_route_while_fenced(self, _):
        assert not self.new_writable
        if not self._step("restore_old_route_while_fenced"):
            return False
        self.maintenance=True
        self.new_route=False
        return True

    def ensure_old_writers_only(self, _):
        assert not self.new_route and not self.new_writable
        assert self.journal.read()["state"]=="rollback-authorized"
        if not self._step("ensure_old_writers_only"):
            return False
        self.new_writers=False
        self.old_writers=True
        return True

    def verify_old_private_health(self, _):
        return self._step("verify_old_private_health") and self.old_writers

    def open_old_route(self, _):
        assert self.old_writers and not self.new_writers and not self.new_route
        assert self.journal.read()["state"]=="rollback-authorized"
        if not self._step("open_old_route"):
            return False
        self.maintenance=False
        return True

    def verify_old_public_health(self, _):
        return self._step("verify_old_public_health") and self.old_writers and not self.maintenance

    def verify_recovery_identity(self, _):

        return self._step("verify_recovery_identity")


class FreshCutoverTests(TestCase):
    def setUp(self):
        self.temp=TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.journal=Journal(Path(self.temp.name)/"fresh.json")
        self.plan=plan()

    def start(self, host):
        return apply(host,self.journal,self.plan,approved_plan_sha256=fingerprint(self.plan))

    def test_exact_distinct_database_and_pin(self):
        validate(self.plan)
        for k,v in (("new_database",self.plan["old_database"]),
                    ("new_database_oid",self.plan["old_database_oid"]),
                    ("new_target","00000000-0000-0000-0000-000000000000"),
                    ("new_database","hookstride_go_staging"),
                    ("candidate_receipt_sha256","not-a-hash")):
            with self.subTest(k=k):
                with self.assertRaises(ValueError):
                    validate({**self.plan,k:v})
        host=FixtureHost(self.journal)
        with self.assertRaisesRegex(ValueError,"approval"):
            apply(host,self.journal,self.plan,approved_plan_sha256="f"*64)
        self.assertFalse(host.events)
        self.assertFalse(self.journal.exists())

    def test_owner_obligations_or_readiness_refused_before_journal_or_writes(self):
        for refused in ("require_recovery_fence","verify_prepared",
                        "verify_no_customer_obligations","verify_new_write_fence"):
            with self.subTest(refused=refused):
                host=FixtureHost(self.journal,refuse=refused)
                with self.assertRaises(ValueError):
                    self.start(host)
                self.assertFalse(self.journal.exists())
                self.assertNotIn("enter_retryable_maintenance",host.events)
                self.assertTrue(host.old_writers)

    def test_success_commits_before_opening_new_and_preserves_old_db(self):
        host=FixtureHost(self.journal)
        self.assertEqual(self.start(host),"opened")
        self.assertEqual(self.journal.read()["state"],"opened")
        for before,after in (
            ("enter_retryable_maintenance","drain_and_stop_legacy_writers"),
            ("drain_and_stop_legacy_writers","verify_new_private_runtime"),
            ("verify_new_private_runtime","switch_new_route_while_fenced"),
            ("switch_new_route_while_fenced","open_new_route"),
        ):
            self.assertLess(host.events.index(before),host.events.index(after))
        self.assertFalse(host.old_writers)
        self.assertTrue(host.new_writable)
        self.assertEqual(recover(host,self.journal),"opened")

    def test_precommit_failure_restores_exact_old_route_without_new_writes(self):
        host=FixtureHost(self.journal,refuse="verify_current_candidate_receipt")
        with self.assertRaises(ValueError):
            self.start(host)
        self.assertEqual(self.journal.read()["state"],"rolled-back")
        self.assertTrue(host.old_writers)
        self.assertFalse(host.new_writable)
        self.assertFalse(host.new_route)
        self.assertNotIn("open_new_route",host.events)

    def test_switch_verification_failure_rollback_no_candidate_writes(self):
        host=FixtureHost(self.journal,refuse="verify_new_route_and_database")
        with self.assertRaises(ValueError):
            self.start(host)
        self.assertEqual(self.journal.read()["state"],"rolled-back")
        self.assertTrue(host.old_writers)
        self.assertFalse(host.new_writable)

    def test_postcommit_failure_fences_new_then_recovers_forward_only(self):
        host=FixtureHost(self.journal,refuse="verify_new_public_health")
        with self.assertRaises(ValueError):
            self.start(host)
        self.assertEqual(self.journal.read()["state"],"committed")
        self.assertFalse(host.new_writable)
        self.assertTrue(host.maintenance)
        self.assertFalse(host.old_writers)
        self.assertNotIn("restore_old_route_while_fenced",host.events)
        host.refuse=None
        self.assertEqual(recover(host,self.journal),"opened")
        self.assertTrue(host.new_writable)
        self.assertNotIn("restore_old_route_while_fenced",host.events)

    def test_interruption_with_unknown_new_write_state_never_rolls_back(self):
        self.journal.begin(self.plan)
        self.journal.advance(self.plan,"prepared","maintenance")
        host=FixtureHost(self.journal)
        host.new_writable=True
        with self.assertRaisesRegex(ValueError,"New writes cannot be excluded"):
            recover(host,self.journal)
        self.assertEqual(self.journal.read()["state"],"maintenance")
        self.assertNotIn("restore_old_route_while_fenced",host.events)

    def test_visible_commit_rename_without_directory_sync_never_opens(self):
        host=FixtureHost(self.journal)
        sync=self.journal._sync_parent
        def fail_commit_sync():
            if self.journal.read()["state"]=="committed":
                raise OSError("synthetic directory sync failure")
            sync()
        self.journal._sync_parent=fail_commit_sync
        with self.assertRaises(OSError):
            self.start(host)
        self.assertEqual(self.journal.read()["state"],"committed")
        self.assertNotIn("open_new_route",host.events)
        with self.assertRaises(OSError):
            recover(host,self.journal)
        self.assertFalse(host.new_writable)
        self.assertNotIn("ensure_new_writers_only",host.events)
        self.journal._sync_parent=sync
        self.assertEqual(recover(host,self.journal),"opened")
        self.assertTrue(host.new_writable)

    def test_rollback_authority_sync_precedes_old_writers(self):
        host=FixtureHost(self.journal,refuse="verify_current_candidate_receipt")
        sync=self.journal._sync_parent
        def fail_rollback_sync():
            if self.journal.read()["state"]=="rollback-authorized":
                raise OSError("synthetic directory sync failure")
            sync()
        self.journal._sync_parent=fail_rollback_sync
        with self.assertRaises(OSError):
            self.start(host)
        self.assertEqual(self.journal.read()["state"],"rollback-authorized")
        self.assertFalse(host.old_writers)
        with self.assertRaises(OSError):
            recover(host,self.journal)
        self.assertNotIn("ensure_old_writers_only",host.events)
        self.journal._sync_parent=sync
        self.assertEqual(recover(host,self.journal),"rolled-back")
        self.assertTrue(host.old_writers)

    def test_reopened_old_authority_recovery_does_not_require_unchanged_backup(self):
        host=FixtureHost(self.journal,refuse="verify_current_candidate_receipt",fail="verify_old_public_health")
        with self.assertRaises(RuntimeError):
            self.start(host)
        self.assertEqual(self.journal.read()["state"],"rollback-authorized")
        self.assertTrue(host.old_writers)
        self.assertFalse(host.maintenance)
        host.fail=None
        host.refuse="verify_old_database_unchanged"
        self.assertEqual(recover(host,self.journal),"rolled-back")
        self.assertFalse(host.new_writable)
        self.assertTrue(host.old_writers)

    def test_committed_journal_cannot_transition_to_old_route(self):
        self.journal.begin(self.plan)
        self.journal.advance(self.plan,"prepared","maintenance")
        self.journal.advance(self.plan,"maintenance","old-drained")
        self.journal.advance(self.plan,"old-drained","new-route-fenced")
        self.journal.advance(self.plan,"new-route-fenced","committed")
        with self.assertRaisesRegex(ValueError,"Invalid journal transition"):
            self.journal.advance(self.plan,"committed","rolled-back")
