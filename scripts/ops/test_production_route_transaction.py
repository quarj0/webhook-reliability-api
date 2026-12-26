import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from production_route_transaction import (
    cutover,
    encode,
    encode_runtime,
    identify,
    identify_runtime,
    reconcile,
    runtime_hides_data_plane,
    writer_lease,
)

OLD = "hookstride-prod-private-candidate-cb0eb42"
NEW = "hookstride-prod-private-candidate-123abcd"
THIRD = "hookstride-prod-private-fallback-9834898"


class RouteTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.journal = root / "journal"
        self.lock = root / "release.lock"
        self.route = root / "dynamic" / "production.yaml"
        self.route.parent.mkdir()
        self.original = encode(OLD).replace(b"\n", b"\r\n")
        self.route.write_bytes(self.original)
        self.route.chmod(0o640)

    def switch(self, probe):
        with writer_lease(self.route, self.lock) as lease:
            return cutover(self.route, self.journal, OLD, NEW, probe, lease=lease)

    def recover(self, probe):
        with writer_lease(self.route, self.lock) as lease:
            return reconcile(self.route, self.journal, probe, lease=lease)

    def test_second_writer_cannot_enter_and_released_lease_cannot_be_reused(self):
        with writer_lease(self.route, self.lock) as lease, self.assertRaises(BlockingIOError):
            self.switch(Mock(return_value=True))
        with self.assertRaisesRegex(RuntimeError, "active writer lease"):
            cutover(self.route, self.journal, OLD, NEW, Mock(), lease=lease)
        self.assertEqual(self.route.read_bytes(), self.original)

    def test_switch_only_after_baseline_check(self):
        def probe(slot):
            self.assertEqual(identify(self.route.read_bytes()), slot)
            return True
        self.switch(probe)
        self.assertEqual(identify(self.route.read_bytes()), NEW)
        self.assertEqual(self.route.stat().st_mode & 0o777, 0o640)
        self.assertEqual((self.journal / "before.json").read_bytes(), self.original)
        self.assertTrue((self.journal / "committed").exists())

    def test_candidate_failure_restores_exact_old_bytes(self):
        probe = Mock(side_effect=[True, RuntimeError("unhealthy"), True])
        with self.assertRaisesRegex(RuntimeError, "previous route verified"):
            self.switch(probe)
        self.assertEqual(self.route.read_bytes(), self.original)
        self.assertTrue((self.journal / "rolled-back").exists())

    def test_failed_rollback_checks_leave_evidence_and_old_route(self):
        with self.assertRaisesRegex(RuntimeError, "restored but not verified"):
            self.switch(Mock(side_effect=[True, False, False]))
        self.assertEqual(self.route.read_bytes(), self.original)
        self.assertFalse((self.journal / "rolled-back").exists())

    def test_unknown_concurrent_route_not_overwritten(self):
        def probe(slot):
            if slot == NEW:
                self.route.write_bytes(encode(THIRD))
                return False
            return True
        with self.assertRaisesRegex(RuntimeError, "Third route state"):
            self.switch(probe)
        self.assertEqual(identify(self.route.read_bytes()), THIRD)

    def test_existing_journal_refuses_new_cutover(self):
        self.journal.mkdir()
        with self.assertRaises(FileExistsError):
            self.switch(Mock(return_value=True))
        self.assertEqual(self.route.read_bytes(), self.original)

    def test_wrong_router_and_missing_baseline_refuse(self):
        data = json.loads(self.original)
        data["http"]["routers"]["hsprod-cutover"]["priority"] = 1
        self.route.write_text(json.dumps(data))
        probe = Mock(return_value=True)
        with self.assertRaises(ValueError):
            self.switch(probe)
        probe.assert_not_called()
        self.assertFalse(self.journal.exists())

    def test_symlink_and_untrusted_permissions_refused(self):
        self.route.chmod(0o666)
        with self.assertRaises(ValueError):
            self.switch(Mock())
        dst = self.route.parent / "other"
        self.route.rename(dst)
        self.route.symlink_to(dst)
        with self.assertRaises((OSError, ValueError)):
            self.switch(Mock())

    def test_no_journal_or_write_when_baseline_unhealthy(self):
        with self.assertRaisesRegex(RuntimeError, "Existing slot"):
            self.switch(Mock(return_value=False))
        self.assertFalse(self.journal.exists())
        self.assertEqual(self.route.read_bytes(), self.original)

    def test_interrupted_switch_restores_previous_under_reconciliation(self):
        def interrupted(slot):
            if slot == NEW:
                raise KeyboardInterrupt
            return True
        with self.assertRaises(KeyboardInterrupt):
            self.switch(interrupted)
        self.assertEqual(identify(self.route.read_bytes()), NEW)
        probe = Mock(return_value=True)
        self.assertEqual(self.recover(probe), "rolled-back")
        probe.assert_called_once_with(OLD)
        self.assertEqual(self.route.read_bytes(), self.original)

    def test_reconciliation_does_not_rollback_committed_routes(self):
        self.switch(Mock(return_value=True))
        self.assertEqual(self.recover(Mock(return_value=True)), "committed")
        self.assertEqual(identify(self.route.read_bytes()), NEW)
        self.route.write_bytes(encode(THIRD))
        with self.assertRaisesRegex(RuntimeError, "disagrees"):
            self.recover(Mock(return_value=True))
        self.assertEqual(identify(self.route.read_bytes()), THIRD)


class RuntimeRouteTests(unittest.TestCase):
    def setUp(self):
        RouteTests.setUp(self)
        self.original = encode_runtime(OLD).replace(b"\n", b"\r\n")
        self.route.write_bytes(self.original)

    def switch(self, probe):
        with writer_lease(self.route, self.lock) as lease:
            return cutover(self.route, self.journal, OLD, NEW, probe, lease=lease, runtime=True)

    def recover(self, probe):
        with writer_lease(self.route, self.lock) as lease:
            return reconcile(self.route, self.journal, probe, lease=lease, runtime=True)

    def test_matching_generations_switch_together(self):
        def probe(slot):
            self.assertEqual(identify_runtime(self.route.read_bytes()), slot)
            return True
        self.switch(probe)
        model = json.loads(self.route.read_bytes())["http"]
        self.assertEqual(
            model["services"]["hsprod-go-cutover"]["loadBalancer"]["servers"],
            [{"url": "http://hookstride-prod-managed-go-api-123abcd:8088"}],
        )
        self.assertTrue(runtime_hides_data_plane(self.route.read_bytes()))
        self.assertFalse(runtime_hides_data_plane(self.original))
        self.assertIn(
            "hsprod-go-public-headers", model["routers"]["hsprod-go-cutover"]["middlewares"],
        )
        self.assertEqual(
            model["middlewares"]["hsprod-go-public-headers"]["headers"]["customResponseHeaders"],
            {"X-Hookstride-Data-Plane": ""},
        )
        self.assertEqual(self.recover(Mock(return_value=True)), "committed")

    def test_runtime_privacy_model_rejects_extra_header_or_arbitrary_middleware(self):
        clean = encode_runtime(OLD, hide_data_plane=True)
        self.assertEqual(identify_runtime(clean), OLD)
        model = json.loads(clean)
        model["http"]["middlewares"]["hsprod-go-public-headers"]["headers"]["customResponseHeaders"][
            "Authorization"
        ] = ""
        with self.assertRaises(ValueError):
            identify_runtime(json.dumps(model))

    def test_runtime_route_is_not_accepted_by_legacy_controller(self):
        with self.assertRaises(ValueError):
            identify(self.original)
        with writer_lease(self.route, self.lock) as lease, self.assertRaises(ValueError):
            cutover(self.route, self.journal, OLD, NEW, Mock(), lease=lease)
        self.assertEqual(self.route.read_bytes(), self.original)

    def test_mixed_generation_and_shared_alias_refused(self):
        for invalid in ("hookstride-prod-managed-go-api-123abcd", "hookstride-production-go-api"):
            model = json.loads(self.original)
            model["http"]["services"]["hsprod-go-cutover"]["loadBalancer"]["servers"] = [
                {"url": f"http://{invalid}:8088"},
            ]
            self.route.write_text(json.dumps(model))
            probe = Mock(return_value=True)
            with self.assertRaises(ValueError):
                self.switch(probe)
            probe.assert_not_called()

    def test_runtime_failed_switch_restores_both_generations(self):
        with self.assertRaises(RuntimeError):
            self.switch(Mock(side_effect=[True, False, True]))
        self.assertEqual(self.route.read_bytes(), self.original)

    def test_runtime_interruption_recovers_both_generations(self):
        with self.assertRaises(KeyboardInterrupt):
            self.switch(Mock(side_effect=[True, KeyboardInterrupt]))
        self.assertEqual(identify_runtime(self.route.read_bytes()), NEW)
        self.assertEqual(self.recover(Mock(return_value=True)), "rolled-back")
        self.assertEqual(self.route.read_bytes(), self.original)
