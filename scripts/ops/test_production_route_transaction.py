import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from production_route_transaction import cutover, encode, identify, reconcile

OLD = "hookstride-prod-private-candidate-cb0eb42"
NEW = "hookstride-prod-private-candidate-123abcd"
THIRD = "hookstride-prod-private-fallback-9834898"


class RouteTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.journal = root / "journal"
        self.route = root / "dynamic" / "production.yaml"
        self.route.parent.mkdir()
        self.original = encode(OLD).replace(b"\n", b"\r\n")
        self.route.write_bytes(self.original)
        self.route.chmod(0o640)

    def test_switch_only_after_baseline_check(self):
        def probe(slot):
            self.assertEqual(identify(self.route.read_bytes()), slot)
            return True
        cutover(self.route, self.journal, OLD, NEW, probe)
        self.assertEqual(identify(self.route.read_bytes()), NEW)
        self.assertEqual(self.route.stat().st_mode & 0o777, 0o640)
        self.assertEqual((self.journal / "before.json").read_bytes(), self.original)
        self.assertTrue((self.journal / "committed").exists())

    def test_candidate_failure_restores_exact_old_bytes(self):
        probe = Mock(side_effect=[True, RuntimeError("unhealthy"), True])
        with self.assertRaisesRegex(RuntimeError, "previous route verified"):
            cutover(self.route, self.journal, OLD, NEW, probe)
        self.assertEqual(self.route.read_bytes(), self.original)
        self.assertTrue((self.journal / "rolled-back").exists())

    def test_failed_rollback_checks_leave_evidence_and_old_route(self):
        with self.assertRaisesRegex(RuntimeError, "restored but not verified"):
            cutover(self.route, self.journal, OLD, NEW, Mock(side_effect=[True, False, False]))
        self.assertEqual(self.route.read_bytes(), self.original)
        self.assertFalse((self.journal / "rolled-back").exists())

    def test_unknown_concurrent_route_not_overwritten(self):
        def probe(slot):
            if slot == NEW:
                self.route.write_bytes(encode(THIRD))
                return False
            return True
        with self.assertRaisesRegex(RuntimeError, "Third route state"):
            cutover(self.route, self.journal, OLD, NEW, probe)
        self.assertEqual(identify(self.route.read_bytes()), THIRD)

    def test_existing_journal_refuses_new_cutover(self):
        self.journal.mkdir()
        with self.assertRaises(FileExistsError):
            cutover(self.route, self.journal, OLD, NEW, Mock(return_value=True))
        self.assertEqual(self.route.read_bytes(), self.original)

    def test_wrong_router_and_missing_baseline_refuse(self):
        data = json.loads(self.original)
        data["http"]["routers"]["hsprod-cutover"]["priority"] = 1
        self.route.write_text(json.dumps(data))
        probe = Mock(return_value=True)
        with self.assertRaises(ValueError):
            cutover(self.route, self.journal, OLD, NEW, probe)
        probe.assert_not_called()
        self.assertFalse(self.journal.exists())

    def test_symlink_and_untrusted_permissions_refused(self):
        self.route.chmod(0o666)
        with self.assertRaises(ValueError):
            cutover(self.route, self.journal, OLD, NEW, Mock())
        dst = self.route.parent / "other"
        self.route.rename(dst)
        self.route.symlink_to(dst)
        with self.assertRaises(OSError):
            cutover(self.route, self.journal, OLD, NEW, Mock())

    def test_no_journal_or_write_when_baseline_unhealthy(self):
        with self.assertRaisesRegex(RuntimeError, "Existing slot"):
            cutover(self.route, self.journal, OLD, NEW, Mock(return_value=False))
        self.assertFalse(self.journal.exists())
        self.assertEqual(self.route.read_bytes(), self.original)

    def test_interrupted_switch_restores_previous_under_reconciliation(self):
        def interrupted(slot):
            if slot == NEW:
                raise KeyboardInterrupt
            return True
        with self.assertRaises(KeyboardInterrupt):
            cutover(self.route, self.journal, OLD, NEW, interrupted)
        self.assertEqual(identify(self.route.read_bytes()), NEW)
        probe = Mock(return_value=True)
        self.assertEqual(reconcile(self.route, self.journal, probe), "rolled-back")
        probe.assert_called_once_with(OLD)
        self.assertEqual(self.route.read_bytes(), self.original)

    def test_reconciliation_does_not_rollback_committed_routes(self):
        cutover(self.route, self.journal, OLD, NEW, Mock(return_value=True))
        self.assertEqual(reconcile(self.route, self.journal, Mock(return_value=True)), "committed")
        self.assertEqual(identify(self.route.read_bytes()), NEW)
        self.route.write_bytes(encode(THIRD))
        with self.assertRaisesRegex(RuntimeError, "disagrees"):
            reconcile(self.route, self.journal, Mock(return_value=True))
        self.assertEqual(identify(self.route.read_bytes()), THIRD)
