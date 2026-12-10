from datetime import UTC, datetime
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import MagicMock, patch
from uuid import UUID

from psycopg import OperationalError
from psycopg.pq import TransactionStatus

from apps.controlplane import go_shopify_handoff_evidence as evidence


class DormantShopifyHandoffTests(TestCase):
    def setUp(self):
        self.scope = {
            "workspace_id": UUID(int=1),
            "project_id": UUID(int=2),
            "allocation_id": UUID(int=3),
            "handoff_epoch": UUID(int=4),
            "compatible_worker": "fixture_compatible_go_worker",
        }
        self.target = MagicMock()
        self.target.info.transaction_status = TransactionStatus.IDLE
        self.cursor = self.target.cursor.return_value.__enter__.return_value
        self.cursor.fetchone.return_value = (True,)
        self.allocation = SimpleNamespace(
            target_id=UUID(int=5),
            epoch=3,
            units=15,
            expires_at=datetime(2030, 1, 1, tzinfo=UTC),
        )
        db = patch.object(
            evidence, "connection", SimpleNamespace(vendor="postgresql", in_atomic_block=False),
        )
        db.start()
        self.addCleanup(db.stop)
        freeze = patch.object(evidence, "_django_fence", return_value=self.allocation)
        self.freeze = freeze.start()
        self.addCleanup(freeze.stop)

    def observe(self):
        return evidence.observe_dormant_shopify_handoff(self.target, **self.scope)

    def test_observation_binds_both_planes_to_exact_commissioning_tuple(self):
        self.assertEqual(self.observe(), evidence.HandoffEvidence(True, True))
        self.freeze.assert_called_once_with(
            workspace=self.scope["workspace_id"], project=self.scope["project_id"],
            handoff=self.scope["handoff_epoch"], allocation=self.scope["allocation_id"],
        )
        sql, args = self.cursor.execute.call_args.args
        self.assertTrue(sql.strip().startswith("SELECT EXISTS"))
        self.assertEqual(args, {
            "workspace": self.scope["workspace_id"],
            "project": self.scope["project_id"],
            "allocation": self.scope["allocation_id"],
            "handoff": self.scope["handoff_epoch"],
            "worker": self.scope["compatible_worker"],
            "target": self.allocation.target_id,
            "grant_epoch": self.allocation.epoch,
            "units": self.allocation.units,
            "expiry": self.allocation.expires_at,
        })
        read_only, timeout, _ = self.cursor.execute.call_args_list
        self.assertIn("READ ONLY", read_only.args[0])
        self.assertIn("statement_timeout", timeout.args[0])

    def test_missing_django_evidence_never_queries_go(self):
        self.freeze.return_value = None
        self.assertEqual(self.observe(), evidence.HandoffEvidence(False, False))
        self.target.transaction.assert_not_called()

    def test_wrong_or_missing_go_authority_never_reports_prepared(self):
        self.cursor.fetchone.return_value = (False,)
        self.assertEqual(self.observe(), evidence.HandoffEvidence(True, False))
        self.cursor.execute.side_effect = OperationalError
        self.assertEqual(self.observe(), evidence.HandoffEvidence(True, False))

    def test_invalid_epoch_or_untrusted_transaction_fails_closed(self):
        self.scope["handoff_epoch"] = UUID(int=0)
        self.assertEqual(self.observe(), evidence.HandoffEvidence(False, False))
        self.scope["handoff_epoch"] = UUID(int=4)
        self.target.info.transaction_status = TransactionStatus.INTRANS
        self.assertEqual(self.observe(), evidence.HandoffEvidence(False, False))
        self.freeze.assert_not_called()
