"""Real disposable same-DB source/target proof, never production grant or payment."""

import hashlib
import os
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from threading import Event
from unittest import skipUnless
from unittest.mock import patch
from uuid import uuid4

from django.db import DatabaseError, close_old_connections, connection, connections, transaction
from django.test import TransactionTestCase
from django.utils import timezone
from psycopg.conninfo import make_conninfo

from apps.billing.event_plan_authority import revoke_event_plan_purchase
from apps.billing.event_plan_runtime import (
    activate_paid_event_plan,
    legacy_intake_allowed,
    paid_purchase_activation_confirmed,
)
from apps.billing.go_escrow import GoEscrowConflict, _settle, require_legacy_intake_authority
from apps.billing.models import (
    EventPlanLegacyReservation,
    EventPlanLotReconciliation,
    EventPlanPurchase,
    WorkspaceGoAllocation,
)
from apps.billing.usd_pricing import RateObservation
from apps.billing.views import _reconcile_verified_payment
from apps.controlplane.models import BillingRecord
from apps.webhooks.models import Account, Project
from tests.test_billing_payment_intents import CONFIG, initialize
from tests.test_event_plan_checkout_authority import (
    INITIALIZE,
    RATE,
    RUNTIME,
    VERIFY,
    EventPlanFixture,
)

ROOT = Path(__file__).resolve().parents[1]
ENABLED = (
    os.environ.get("HOOKSTRIDE_TEST_EVENT_PLAN_METER") == "1"
    and connection.vendor == "postgresql"
)


@skipUnless(ENABLED, "requires dedicated disposable PostgreSQL proof")
@CONFIG
class EventPlanMeterFoundationTests(EventPlanFixture, TransactionTestCase):
    def setUp(self):
        super().setUp()
        # Never install/drop target schema outside the dedicated real test DB.
        self.assertEqual(connection.settings_dict["HOST"], "127.0.0.1")
        self.assertTrue(connection.settings_dict["NAME"].startswith("test_hookstride_ci"))
        self.assertEqual(os.environ.get("RUNNER_ENVIRONMENT"), "github-hosted")
        with connection.cursor() as cursor:
            cursor.execute("DROP SCHEMA IF EXISTS hookstride_data CASCADE")
        binary=os.environ.get("HOOKSTRIDE_EVENT_PLAN_TEST_GO_BINARY")
        self.assertTrue(binary and Path(binary).is_file())
        cfg=connection.settings_dict
        dsn=make_conninfo(
            host=cfg["HOST"],port=cfg["PORT"],dbname=cfg["NAME"],
            user=cfg["USER"],password=cfg["PASSWORD"],sslmode="disable",
        )
        subprocess.run(
            [binary,"init-schema"],check=True,timeout=20,
            env={"HOOKSTRIDE_DATA_PLANE_DATABASE_URL":dsn,"PATH":os.defpath},
            capture_output=True,
        )
        with connection.cursor() as cursor:
            cursor.execute((ROOT / "dataplane/event_plan_meter.sql").read_text())
            cursor.execute(
                "SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton"
            )
            self.target = cursor.fetchone()[0]
            cursor.execute(
                """INSERT INTO hookstride_data.projects(id,config_expires_at)
                   VALUES(%s,clock_timestamp()+interval '2 hours')""",
                (self.project.pk,),
            )
            cursor.execute(
                """INSERT INTO hookstride_data.workspace_intake_projects(project_id,workspace_id)
                   VALUES(%s,%s)""",
                (self.project.pk,self.project.account_id),
            )
        self.addCleanup(self.drop_target_schema)

    def drop_target_schema(self):
        if connection.settings_dict["NAME"].startswith("test_hookstride_ci"):
            with connection.cursor() as cursor:
                cursor.execute("DROP SCHEMA IF EXISTS hookstride_data CASCADE")

    def tearDown(self):
        self.drop_target_schema()
        super().tearDown()

    def make_purchase(self, plan="flex", units=25_000):
        with (
            patch(RUNTIME, return_value=True),
            patch(RATE, return_value=RateObservation(Decimal("10"), timezone.now())),
            patch(INITIALIZE, side_effect=initialize),
        ):
            q = self.quote(plan, units)
            self.assertEqual(q.status_code, 201, q.data)
            initial = self.pay(q.data, key=f"meter-{uuid4()}")
            self.assertEqual(initial.status_code, 201, initial.data)
        charge = BillingRecord.objects.get(external_id=initial.data["reference"])
        with patch(VERIFY, return_value=self.verified_payment(charge)):
            self.assertEqual(_reconcile_verified_payment(charge.external_id), "succeeded")
        return EventPlanPurchase.objects.get(record=charge)

    def legacy_balance(self, *, settled=True):
        subscription=self.project.subscription
        subscription.plan_code="flex"
        subscription.provider="direct"
        subscription.metadata={"flex_credits":8}
        subscription.save(update_fields=["plan_code","provider","metadata"])
        now=timezone.now()
        row=WorkspaceGoAllocation.objects.create(
            workspace_id=self.project.account_id,subscription=subscription,
            target_id=self.target,epoch=1,month=now.date().replace(day=1),
            source=WorkspaceGoAllocation.Source.FLEX,expires_at=now+timedelta(days=5),
            units=8,project_ids=[str(self.project.pk)],
        )
        with connection.cursor() as cursor:
            cursor.execute(
                """INSERT INTO hookstride_data.workspace_intake_grants
                   (workspace_id,month,allocated,expires_at,allocation_id,allocation_epoch)
                   VALUES(%s,%s,%s,%s,%s,%s)""",
                (row.workspace_id,row.month,row.units,row.expires_at,row.pk,row.epoch),
            )
            cursor.execute(
                """INSERT INTO hookstride_data.workspace_intake_grant_projects
                   (allocation_id,project_id) VALUES(%s,%s)""",
                (row.pk,self.project.pk),
            )
            cursor.execute(
                "INSERT INTO hookstride_data.monthly_usage(project_id,month,accepted) "
                "VALUES(%s,%s,3)",
                (self.project.pk,row.month),
            )
            if settled:
                cursor.execute(
                    "UPDATE hookstride_data.workspace_intake_grants "
                    "SET sealed_at=clock_timestamp() WHERE allocation_id=%s RETURNING sealed_at",
                    (row.pk,),
                )
                sealed=cursor.fetchone()[0]
        if settled:
            _settle(row.workspace_id,row.pk,3,{str(self.project.pk):3},observed_at=sealed)
            row.refresh_from_db()
            subscription.refresh_from_db()
        return subscription,row

    def reserve_legacy(self, subscription, old, purchase, **overrides):
        data = {
            "workspace_id": self.project.account_id, "subscription": subscription,
            "transition_purchase": purchase, "legacy_allocation": old,
            "target_id": self.target, "units": 5, "balance_before": 5,"balance_after": 0,
            "legacy_allocated": old.units, "legacy_consumed": old.consumed,
            "reserved_at": timezone.now(),
        }
        row = EventPlanLegacyReservation.objects.create(**{**data, **overrides})
        row.refresh_from_db()
        return row

    def stamp_fixture_activation(self, purchase):
        # Synthetic owner-only activation witness. No production writer/grant.
        purchase.activated_at = timezone.now()
        purchase.activation_digest = hashlib.sha256(purchase.pk.bytes).hexdigest()
        if purchase.plan_code == "team":
            purchase.period_starts_at = purchase.activated_at
            purchase.period_ends_at = purchase.activated_at+timedelta(days=30)
        purchase.save(update_fields=[
            "activated_at","activation_digest","period_starts_at","period_ends_at",
        ])

    def publish_fixture_lot(self, purchase, legacy=None):
        lot_id = uuid4()
        if legacy:
            policy, kind, units = "event-v1","flex",legacy.units
            terms, digest = legacy.terms_sha256,legacy.reservation_digest
            purchase_id, reservation_id, ends = None,legacy.pk,None
        else:
            policy,kind,units = purchase.payload_policy,purchase.plan_code,purchase.credit_units
            terms,digest = purchase.quote.terms_digest,purchase.activation_digest
            purchase_id,reservation_id,ends = purchase.pk,None,purchase.period_ends_at
        with connection.cursor() as cursor:
            cursor.execute(
                """INSERT INTO hookstride_data.event_plan_meter_lots
                   (lot_id,workspace_id,target_id,purchase_id,source_reservation_id,kind,policy,
                    terms_sha256,runtime_manifest_digest,activation_digest,allocated,
                    activated_at,period_ends_at)
                   VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (lot_id,self.project.account_id,self.target,purchase_id,reservation_id,kind,policy,
                 terms,purchase.quote.policy.runtime_manifest_digest,digest,units,
                 purchase.activated_at,ends),
            )
            cursor.execute(
                """INSERT INTO hookstride_data.event_plan_meter_projects
                   (lot_id,workspace_id,project_id) VALUES(%s,%s,%s)""",
                (lot_id,self.project.account_id,self.project.pk),
            )
            cursor.execute(
                """UPDATE hookstride_data.event_plan_meter_lots
                   SET published_at=activated_at,
                       authority_until=clock_timestamp()+interval '90 seconds'
                   WHERE lot_id=%s""",
                (lot_id,),
            )
        return lot_id

    def handoff(self, purchase, subscription, old):
        with transaction.atomic():
            legacy = self.reserve_legacy(subscription,old,purchase)
            self.stamp_fixture_activation(purchase)
            payload_lot = self.publish_fixture_lot(purchase)
            old_lot = self.publish_fixture_lot(purchase,legacy)
        return payload_lot,old_lot,legacy

    def debit(self, receipt_id=None, size=262144, kind="outbound", target=None, project=None,
              digest=None):
        receipt_id = receipt_id or uuid4()
        digest = digest or hashlib.sha256(receipt_id.bytes).hexdigest()
        with connection.cursor() as cursor:
            cursor.execute(
                """SELECT * FROM hookstride_data.event_plan_meter_debit(%s,%s,%s,%s,%s,%s,%s)""",
                (self.project.account_id,target or self.target,project or self.project.pk,
                 receipt_id,kind,size,digest),
            )
            return cursor.fetchone()

    def consumed(self, lot_id):
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT consumed FROM hookstride_data.event_plan_meter_lots WHERE lot_id=%s",
                (lot_id,),
            )
            return cursor.fetchone()[0]

    def test_actual_custom_preparation_blocks_with_versioned_lot(self):
        purchase = self.make_purchase()
        with transaction.atomic():
            self.stamp_fixture_activation(purchase)
            self.publish_fixture_lot(purchase)
        with connection.cursor() as cursor:
            cursor.execute((ROOT / "dataplane/custom_period_foundation.sql").read_text())
            cursor.execute(
                "SELECT hookstride_data.custom_conflicting_event_plan_lot(%s)",
                (self.project.account_id,),
            )
            self.assertTrue(cursor.fetchone()[0])
        with (
            self.assertRaisesMessage(DatabaseError, "custom preparation scope unavailable"),
            connection.cursor() as cursor,
        ):
            cursor.execute(
                """INSERT INTO hookstride_data.custom_period_preparations
                   (period_id,workspace_id,target_id,billing_record_id,project_ids,
                    allocated,project_limit,retention_days,delivery_capacity_per_second,
                    payload_policy,terms_sha256,runtime_manifest_digest,expires_at)
                   VALUES(%s,%s,%s,%s,ARRAY[%s]::uuid[],1000000,10,90,50,
                          'payload-64kib-v1',%s,%s,clock_timestamp()+interval '5 minutes')""",
                (uuid4(),self.project.account_id,self.target,uuid4(),self.project.pk,
                 "a"*64,"b"*64),
            )

    def test_actual_atomic_event_plan_activation_settles_old_flex(self):
        subscription,old=self.legacy_balance(settled=False)
        purchase=self.make_purchase("team",250_000)
        workspace=self.project.account_id
        params={"workspace_id":workspace,"purchase_id":purchase.pk,"target_id":self.target}
        self.assertTrue(legacy_intake_allowed(workspace))
        require_legacy_intake_authority(workspace)
        self.assertFalse(paid_purchase_activation_confirmed(purchase))
        with self.assertRaises(GoEscrowConflict):
            activate_paid_event_plan(**params)
        runtime="apps.billing.event_plan_runtime.activation_runtime_ready"
        publisher="apps.billing.event_plan_runtime._publish_lot"
        with (
            patch(runtime,return_value=True),
            patch(publisher,side_effect=GoEscrowConflict("synthetic publication failure")),
            self.assertRaisesMessage(GoEscrowConflict,"synthetic publication failure"),
        ):
            activate_paid_event_plan(**params)
        old.refresh_from_db()
        subscription.refresh_from_db()
        purchase.refresh_from_db()
        self.assertEqual(subscription.metadata["flex_credits"],8)
        self.assertIsNone(old.consumed)
        self.assertIsNone(purchase.activated_at)
        self.assertFalse(EventPlanLegacyReservation.objects.exists())
        self.assertTrue(legacy_intake_allowed(workspace))
        with connection.cursor() as cursor:
            cursor.execute("SELECT sealed_at,consumed FROM hookstride_data.workspace_intake_grants "
                           "WHERE allocation_id=%s",(old.pk,))
            self.assertEqual(cursor.fetchone(),(None,3))
        with patch(runtime,return_value=True):
            purchase=activate_paid_event_plan(**params)
        old.refresh_from_db()
        subscription.refresh_from_db()
        self.assertEqual(old.consumed,3)
        self.assertEqual(old.project_usage,{str(self.project.pk):3})
        self.assertEqual(subscription.metadata["flex_credits"],0)
        self.assertEqual(purchase.period_ends_at-purchase.period_starts_at,timedelta(days=30))
        self.assertEqual(EventPlanLegacyReservation.objects.get().units,5)
        self.assertTrue(paid_purchase_activation_confirmed(purchase))
        self.assertFalse(legacy_intake_allowed(workspace))
        with self.assertRaisesMessage(GoEscrowConflict,"Event plan authority"):
            require_legacy_intake_authority(workspace)
        self.assertEqual(self.debit(),("payload-64kib-v1",4,False))
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT policy,allocated,consumed FROM hookstride_data.event_plan_meter_lots "
                "ORDER BY policy",
            )
            self.assertEqual(cursor.fetchall(),[("event-v1",5,0),("payload-64kib-v1",250000,4)])
        with self.assertRaises(GoEscrowConflict):
            activate_paid_event_plan(**params)

    def test_unreconciled_sealed_legacy_grant_rolls_back_paid_clock(self):
        subscription,old=self.legacy_balance(settled=False)
        purchase=self.make_purchase()
        with (
            self.assertRaisesMessage(DatabaseError,"Event plan legacy reconciliation differs"),
            transaction.atomic(),
        ):
            with connection.cursor() as cursor:
                cursor.execute(
                    "UPDATE hookstride_data.workspace_intake_grants "
                    "SET sealed_at=clock_timestamp() WHERE allocation_id=%s",(old.pk,),
                )
            self.stamp_fixture_activation(purchase)
            self.publish_fixture_lot(purchase)
        purchase.refresh_from_db()
        subscription.refresh_from_db()
        self.assertIsNone(purchase.activated_at)
        self.assertEqual(subscription.metadata["flex_credits"],8)
        with connection.cursor() as cursor:
            cursor.execute("SELECT sealed_at FROM hookstride_data.workspace_intake_grants "
                           "WHERE allocation_id=%s",(old.pk,))
            self.assertIsNone(cursor.fetchone()[0])

    def test_unexpired_cancelled_legacy_team_funding_remains_protected(self):
        purchase=self.make_purchase()
        subscription=self.project.subscription
        subscription.plan_code="team"
        subscription.status=subscription.Status.INACTIVE
        subscription.current_period_end=timezone.now()+timedelta(days=2)
        subscription.save(update_fields=["plan_code","status","current_period_end"])
        with (
            patch("apps.billing.event_plan_runtime.activation_runtime_ready",return_value=True),
            self.assertRaisesMessage(GoEscrowConflict,"legacy Team period retains"),
        ):
            activate_paid_event_plan(
                workspace_id=self.project.account_id,purchase_id=purchase.pk,target_id=self.target,
            )
        purchase.refresh_from_db()
        self.assertIsNone(purchase.activated_at)
        self.assertTrue(legacy_intake_allowed(self.project.account_id))

    def test_initial_target_cannot_debit_before_paid_commit(self):
        purchase=self.make_purchase()
        with (
            self.assertRaisesMessage(DatabaseError,"Event plan target witness missing"),
            transaction.atomic(),
        ):
            self.stamp_fixture_activation(purchase)
            lot=self.publish_fixture_lot(purchase)
            self.assertEqual(self.debit(),("payload-64kib-v1",4,False))
            self.assertEqual(self.consumed(lot),4)
        purchase.refresh_from_db()
        self.assertIsNone(purchase.activated_at)

    def test_initial_target_must_include_exact_full_production_roster(self):
        sibling=Project.objects.create(
            account_id=self.project.account_id,name="Sibling",slug="synthetic-sibling",
            environment=Project.Environment.PRODUCTION,
        )
        with connection.cursor() as cursor:
            cursor.execute(
                """INSERT INTO hookstride_data.projects(id,config_expires_at)
                   VALUES(%s,clock_timestamp()+interval '2 hours')""",(sibling.pk,),
            )
            cursor.execute(
                "INSERT INTO hookstride_data.workspace_intake_projects(project_id,workspace_id) "
                "VALUES(%s,%s)",(sibling.pk,self.project.account_id),
            )
        purchase=self.make_purchase()
        with (
            self.assertRaisesMessage(DatabaseError,"Event plan initial roster differs"),
            transaction.atomic(),
        ):
            self.stamp_fixture_activation(purchase)
            self.publish_fixture_lot(purchase)
        purchase.refresh_from_db()
        self.assertIsNone(purchase.activated_at)

    def test_new_team_clock_without_same_db_target_is_rolled_back(self):
        purchase = self.make_purchase("team",250_000)
        with self.assertRaises(DatabaseError), transaction.atomic():
            self.stamp_fixture_activation(purchase)
        purchase.refresh_from_db()
        self.assertIsNone(purchase.activated_at)
        self.assertIsNone(purchase.period_starts_at)
        self.assertIsNone(purchase.period_ends_at)

    def test_source_debit_rolls_back_without_exact_both_target_lots(self):
        subscription,old = self.legacy_balance()
        purchase = self.make_purchase()
        with self.assertRaises(DatabaseError), transaction.atomic():
            self.reserve_legacy(subscription,old,purchase,legacy_consumed=2)
        subscription.refresh_from_db()
        self.assertEqual(subscription.metadata["flex_credits"],5)
        with self.assertRaises(DatabaseError), transaction.atomic():
            self.reserve_legacy(subscription,old,purchase)
            self.stamp_fixture_activation(purchase)
            self.publish_fixture_lot(purchase)  # no legacy target projection
        purchase.refresh_from_db()
        subscription.refresh_from_db()
        self.assertEqual(subscription.metadata["flex_credits"],5)
        self.assertIsNone(purchase.activated_at)
        self.assertFalse(EventPlanLegacyReservation.objects.exists())

    def test_mixed_legacy_and_payload_exact_once_across_concurrent_receipts(self):
        subscription,old = self.legacy_balance()
        purchase = self.make_purchase()
        payload_lot,old_lot,legacy = self.handoff(purchase,subscription,old)
        subscription.refresh_from_db()
        self.assertEqual(subscription.metadata["flex_credits"],0)
        self.assertEqual(legacy.units,5)
        self.assertRegex(legacy.reservation_digest,r"^[a-f0-9]{64}$")
        receipt = uuid4()
        self.assertEqual(self.debit(receipt),("event-v1",1,False))
        self.assertEqual(self.debit(receipt),("event-v1",1,True))
        with self.assertRaises(DatabaseError):
            self.debit(receipt,size=65537)
        self.assertEqual(self.consumed(old_lot),1)
        self.assertEqual(self.consumed(payload_lot),0)

        def call(_):
            close_old_connections()
            try:
                return self.debit()
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=6) as pool:
            result = list(pool.map(call,range(9)))
        self.assertEqual(result.count(("event-v1",1,False)),4)
        self.assertEqual(result.count(("payload-64kib-v1",4,False)),5)
        self.assertEqual(self.consumed(old_lot),5)
        self.assertEqual(self.consumed(payload_lot),20)
        self.assertEqual(self.debit(size=0,kind="inbound"),("payload-64kib-v1",1,False))
        self.assertEqual(self.debit(size=65536),("payload-64kib-v1",1,False))
        self.assertEqual(self.debit(size=65537,kind="manual_replay"),
                         ("payload-64kib-v1",2,False))
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT consumed FROM hookstride_data.workspace_intake_grants "
                "WHERE allocation_id=%s",
                (old.pk,),
            )
            self.assertEqual(cursor.fetchone()[0],3)
            cursor.execute(
                "SELECT count(*),sum(units) FROM hookstride_data.event_plan_meter_receipts"
            )
            self.assertEqual(cursor.fetchone(),(13,29))
        for kwargs in ({"size":262145},{"kind":"automatic_retry"},{"target":uuid4()},
                       {"project":uuid4()}):
            with self.assertRaises(DatabaseError):
                self.debit(**kwargs)
        self.assertEqual(self.consumed(payload_lot),24)

        # An approved versioned lot must also fence the *old* publisher.
        # The legacy monthly-usage debit remains denied by the sealed grant
        # even before the new metered runtime is wired.
        with (
            self.assertRaisesMessage(DatabaseError, "event plan meter authority still open"),
            connection.cursor() as cursor,
        ):
            cursor.execute(
                """INSERT INTO hookstride_data.workspace_intake_grants
                   (workspace_id,month,allocated,expires_at,allocation_id,allocation_epoch)
                   VALUES(%s,%s,10,clock_timestamp()+interval '40 days',%s,2)""",
                (self.project.account_id,(old.month+timedelta(days=32)).replace(day=1),uuid4()),
            )
        with (
            self.assertRaisesMessage(DatabaseError, "event plan meter authority still open"),
            connection.cursor() as cursor,
        ):
            cursor.execute(
                "UPDATE hookstride_data.workspace_intake_grants "
                "SET sealed_at=NULL WHERE allocation_id=%s",
                (old.pk,),
            )
        with (
            self.assertRaisesMessage(DatabaseError, "workspace intake grant unavailable"),
            connection.cursor() as cursor,
        ):
            cursor.execute(
                "UPDATE hookstride_data.monthly_usage SET accepted=accepted+1 "
                "WHERE project_id=%s AND month=%s",
                (self.project.pk,old.month),
            )
        self.assertEqual(self.consumed(payload_lot),24)

    def test_team_period_first_then_old_credit_and_immediate_source_stop(self):
        subscription,old = self.legacy_balance()
        flex = self.make_purchase()
        flex_lot,legacy_lot,_ = self.handoff(flex,subscription,old)
        team = self.make_purchase("team",250_000)
        with transaction.atomic():
            self.stamp_fixture_activation(team)
            team_lot = self.publish_fixture_lot(team)
        self.assertEqual(self.debit(),("payload-64kib-v1",4,False))
        self.assertEqual(self.consumed(team_lot),4)
        self.assertEqual(self.consumed(legacy_lot),0)
        team.seal_requested_at = timezone.now()
        team.save(update_fields=["seal_requested_at"])
        self.assertEqual(self.debit(),("event-v1",1,False))
        self.assertEqual(self.consumed(team_lot),4)
        self.assertEqual(self.consumed(legacy_lot),1)
        self.assertEqual(self.consumed(flex_lot),0)

    def test_account_deactivation_and_lock_wait_expiry_are_fail_closed(self):
        purchase = self.make_purchase()
        with transaction.atomic():
            self.stamp_fixture_activation(purchase)
            lot = self.publish_fixture_lot(purchase)
        # An actual advisory lock waiter must read the real clock afterwards.
        with connection.cursor() as cursor:
            cursor.execute(
                """UPDATE hookstride_data.event_plan_meter_lots
                   SET authority_until=clock_timestamp()+interval '2 seconds' WHERE lot_id=%s""",
                (lot,),
            )
        held, release = Event(), Event()

        def hold_advisory():
            close_old_connections()
            try:
                with transaction.atomic(), connection.cursor() as cursor:
                    cursor.execute(
                        "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
                        (f"hookstride-go-escrow:{self.project.account_id}",),
                    )
                    held.set()
                    if not release.wait(timeout=10):
                        raise AssertionError("Fixture advisory release missing.")
            finally:
                connections.close_all()

        def debit_waiter():
            close_old_connections()
            try:
                return self.debit()
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            holder = pool.submit(hold_advisory)
            self.assertTrue(held.wait(timeout=5))
            waiter = pool.submit(debit_waiter)
            try:
                time.sleep(2.1)
            finally:
                release.set()
                holder.result(timeout=5)
            with self.assertRaises(DatabaseError):
                waiter.result(timeout=5)
        self.assertEqual(self.consumed(lot),0)
        with connection.cursor() as cursor:
            cursor.execute(
                """UPDATE hookstride_data.event_plan_meter_lots
                   SET authority_until=clock_timestamp()+interval '90 seconds' WHERE lot_id=%s""",
                (lot,),
            )

        held, release = Event(), Event()

        def deactivate_account():
            close_old_connections()
            try:
                with transaction.atomic():
                    account = Account.objects.select_for_update().get(pk=self.project.account_id)
                    account.is_active = False
                    account.save(update_fields=["is_active"])
                    held.set()
                    if not release.wait(timeout=10):
                        raise AssertionError("Fixture account release missing.")
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=1) as pool:
            holder = pool.submit(deactivate_account)
            try:
                self.assertTrue(held.wait(timeout=5))
                # NOWAIT must fail closed, not deadlock with the account writer.
                with self.assertRaises(DatabaseError):
                    self.debit()
                self.assertEqual(self.consumed(lot),0)
            finally:
                release.set()
                holder.result(timeout=5)
        with self.assertRaises(DatabaseError):
            self.debit()
        self.assertEqual(self.consumed(lot),0)
        with connection.cursor() as cursor:
            cursor.execute("SELECT count(*) FROM hookstride_data.event_plan_meter_receipts")
            self.assertEqual(cursor.fetchone()[0],0)

    def _install_financial_reconciliation(self):
        with connection.cursor() as cursor:
            cursor.execute((ROOT/"dataplane/event_plan_financial_reconciliation.sql").read_text())

    def _reconcile_lot(self,lot):
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT hookstride_data.reconcile_event_plan_lot(%s,%s,%s)",
                (self.project.account_id,self.target,lot),
            )
            return cursor.fetchone()[0]

    def test_financial_revoked_pack_and_unexpired_team_are_exact(self):
        self._install_financial_reconciliation()
        purchase=self.make_purchase()
        with transaction.atomic():
            self.stamp_fixture_activation(purchase)
            lot=self.publish_fixture_lot(purchase)
        self.assertEqual(self.debit(size=65537),("payload-64kib-v1",2,False))
        with self.assertRaises(DatabaseError):
            self._reconcile_lot(lot)
        with self.assertRaises(DatabaseError),connection.cursor() as cursor:
            cursor.execute(
                "UPDATE hookstride_data.event_plan_meter_lots SET sealed_at=clock_timestamp() "
                "WHERE lot_id=%s",
                (lot,),
            )
        with self.assertRaises(DatabaseError),connection.cursor() as cursor:
            cursor.execute(
                "UPDATE hookstride_data.event_plan_lot_project_usage SET units=units+1 "
                "WHERE lot_id=%s",
                (lot,),
            )
        with transaction.atomic():
            revoke_event_plan_purchase(purchase.record)
        self.assertEqual(self._reconcile_lot(lot),"revoked")
        self.assertEqual(self._reconcile_lot(lot),"revoked")
        row=EventPlanLotReconciliation.objects.get(pk=lot)
        self.assertEqual((row.purchase_id,row.consumed,row.allocated,row.policy),
                         (purchase.pk,2,25000,"payload-64kib-v1"))
        self.assertEqual(row.project_usage,{str(self.project.pk):2})
        self.assertFalse(legacy_intake_allowed(self.project.account_id))
        with self.assertRaises(DatabaseError):
            EventPlanLotReconciliation.objects.filter(pk=lot).update(consumed=0)
        team=self.make_purchase("team",250_000)
        with transaction.atomic():
            self.stamp_fixture_activation(team)
            team_lot=self.publish_fixture_lot(team)
        self.assertEqual(self.debit(size=1),("payload-64kib-v1",1,False))
        with self.assertRaises(DatabaseError):
            self._reconcile_lot(team_lot)
        self.assertFalse(EventPlanLotReconciliation.objects.filter(pk=team_lot).exists())

    def test_financial_grandfathered_lot_settlement_preserves_active_payload_pack(self):
        self._install_financial_reconciliation()
        subscription,old=self.legacy_balance()
        purchase=self.make_purchase()
        payload_lot,legacy_lot,reservation=self.handoff(purchase,subscription,old)
        for _ in range(5):
            self.assertEqual(self.debit(),("event-v1",1,False))
        self.assertEqual(self._reconcile_lot(legacy_lot),"consumed")
        row=EventPlanLotReconciliation.objects.get(pk=legacy_lot)
        self.assertEqual((row.legacy_reservation_id,row.policy,row.allocated,row.consumed),
                         (reservation.pk,"event-v1",5,5))
        self.assertEqual(row.project_usage,{str(self.project.pk):5})
        with self.assertRaises(DatabaseError):
            self._reconcile_lot(payload_lot)
        self.assertEqual(self.debit(size=65537),("payload-64kib-v1",2,False))
        self.assertEqual(self.consumed(payload_lot),2)

    def test_many_receipts_adjacent_delta_and_same_policy_split(self):
        self._install_financial_reconciliation()
        first = self.make_purchase()
        with transaction.atomic():
            self.stamp_fixture_activation(first)
            first_lot = self.publish_fixture_lot(first)
        # A distinct pack size issues a fresh signed preview; identical
        # previews in the same second intentionally share a consumed digest.
        second = self.make_purchase(units=100_000)
        with transaction.atomic():
            self.stamp_fixture_activation(second)
            second_lot = self.publish_fixture_lot(second)
        started = time.monotonic()
        for index in range(6249):
            if index % 500 == 0:
                with connection.cursor() as cursor:
                    cursor.execute(
                        """UPDATE hookstride_data.event_plan_meter_lots
                           SET authority_until=clock_timestamp()+interval '90 seconds'
                           WHERE lot_id IN (%s,%s)""",
                        (first_lot,second_lot),
                    )
            self.assertEqual(self.debit(),("payload-64kib-v1",4,False))
        self.assertEqual(self.debit(size=65537),("payload-64kib-v1",2,False))
        receipt = uuid4()
        self.assertEqual(self.debit(receipt),("payload-64kib-v1",4,False))
        self.assertEqual(self.consumed(first_lot),25000)
        self.assertEqual(self.consumed(second_lot),2)
        with connection.cursor() as cursor:
            cursor.execute(
                """SELECT array_agg(units ORDER BY units)
                   FROM hookstride_data.event_plan_meter_parts
                   WHERE workspace_id=%s AND project_id=%s AND receipt_id=%s""",
                (self.project.account_id,self.project.pk,receipt),
            )
            self.assertEqual(cursor.fetchone()[0],[2,2])
            for lot in (first_lot,second_lot):
                cursor.execute(
                    "SELECT hookstride_data.event_plan_meter_verify_lot(%s,%s)",
                    (self.project.account_id,lot),
                )
                self.assertTrue(cursor.fetchone()[0])
        with self.assertRaises(DatabaseError), connection.cursor() as cursor:
            cursor.execute(
                """UPDATE hookstride_data.event_plan_meter_lots
                   SET consumed=consumed+1 WHERE lot_id=%s""",(second_lot,),
            )
        self.assertEqual(self.consumed(second_lot),2)
        self.assertEqual(self._reconcile_lot(first_lot),"consumed")
        row=EventPlanLotReconciliation.objects.get(pk=first_lot)
        self.assertEqual(row.project_usage,{str(self.project.pk):25000})
        self.assertEqual(row.consumed,25000)
        with self.assertRaises(DatabaseError):
            self._reconcile_lot(second_lot)
        print(f"Synthetic adjacent debit fixture: 6251 receipts in {time.monotonic()-started:.2f}s")

    def test_dormant_no_normal_initializer_or_runtime_role_grant(self):
        text = (ROOT / "dataplane" / "schema.go").read_text()
        self.assertNotIn("event_plan_meter.sql",text)
        with connection.cursor() as cursor:
            cursor.execute("CREATE ROLE event_plan_meter_fixture_reader NOLOGIN")
        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    "ALTER DEFAULT PRIVILEGES IN SCHEMA hookstride_data "
                    "GRANT SELECT ON TABLES TO event_plan_meter_fixture_reader"
                )
            with self.assertRaises(DatabaseError), connection.cursor() as cursor:
                cursor.execute("SELECT hookstride_data.event_plan_meter_assert_owner_only()")
            with connection.cursor() as cursor:
                cursor.execute(
                    "ALTER DEFAULT PRIVILEGES IN SCHEMA hookstride_data "
                    "REVOKE SELECT ON TABLES FROM event_plan_meter_fixture_reader"
                )
                cursor.execute(
                    "GRANT SELECT ON hookstride_data.event_plan_meter_lots "
                    "TO event_plan_meter_fixture_reader"
                )
            with self.assertRaises(DatabaseError), connection.cursor() as cursor:
                cursor.execute("SELECT hookstride_data.event_plan_meter_assert_owner_only()")
            with connection.cursor() as cursor:
                cursor.execute(
                    "REVOKE SELECT ON hookstride_data.event_plan_meter_lots "
                    "FROM event_plan_meter_fixture_reader"
                )
                cursor.execute("GRANT pg_read_all_data TO event_plan_meter_fixture_reader")
            with self.assertRaises(DatabaseError), connection.cursor() as cursor:
                cursor.execute("SELECT hookstride_data.event_plan_meter_assert_owner_only()")
            with connection.cursor() as cursor:
                cursor.execute("REVOKE pg_read_all_data FROM event_plan_meter_fixture_reader")
                cursor.execute("SELECT hookstride_data.event_plan_meter_assert_owner_only()")
            with (
                self.assertRaises(DatabaseError),
                transaction.atomic(),
                connection.cursor() as cursor,
            ):
                cursor.execute("SET LOCAL ROLE event_plan_meter_fixture_reader")
                cursor.execute("SELECT * FROM hookstride_data.event_plan_meter_lots")
            with (
                self.assertRaises(DatabaseError),
                transaction.atomic(),
                connection.cursor() as cursor,
            ):
                cursor.execute("SET LOCAL ROLE event_plan_meter_fixture_reader")
                cursor.execute(
                    """SELECT * FROM hookstride_data.event_plan_meter_debit(
                    %s,%s,%s,%s,'outbound',1,%s)""",
                    (self.project.account_id,self.target,self.project.pk,uuid4(),"a"*64),
                )
        finally:
            with connection.cursor() as cursor:
                cursor.execute(
                    "ALTER DEFAULT PRIVILEGES IN SCHEMA hookstride_data "
                    "REVOKE SELECT ON TABLES FROM event_plan_meter_fixture_reader"
                )
                cursor.execute(
                    "REVOKE SELECT ON hookstride_data.event_plan_meter_lots "
                    "FROM event_plan_meter_fixture_reader"
                )
                cursor.execute("REVOKE pg_read_all_data FROM event_plan_meter_fixture_reader")
                cursor.execute("DROP ROLE event_plan_meter_fixture_reader")
