"""Real disposable same-DB source/target proof, never production grant or payment."""

import base64
import hashlib
import os
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from threading import Event
from unittest import skipUnless
from unittest.mock import patch
from uuid import uuid4

from django.db import DatabaseError, close_old_connections, connection, connections, transaction
from django.db.models.deletion import ProtectedError
from django.test import TransactionTestCase, override_settings
from django.utils import timezone
from psycopg import Error, connect
from psycopg.conninfo import make_conninfo

from apps.billing.custom_checkout import digest, terms_for
from apps.billing.event_plan_authority import (
    plan_price_snapshot,
    revoke_event_plan_purchase,
    versioned_purchase_terms,
)
from apps.billing.event_plan_free import activate_free_period
from apps.billing.event_plan_runtime import (
    activate_paid_event_plan,
    legacy_intake_allowed,
    legacy_purchase_allowed,
    paid_purchase_activation_confirmed,
)
from apps.billing.go_escrow import GoEscrowConflict, _settle, require_legacy_intake_authority
from apps.billing.models import (
    BillingCheckoutIntent,
    EventPlanCheckoutPolicy,
    EventPlanCheckoutQuote,
    EventPlanFreePeriod,
    EventPlanLegacyReservation,
    EventPlanLotReconciliation,
    EventPlanPurchase,
    WorkspaceGoAllocation,
)
from apps.billing.purchase_terms import snapshot_plan
from apps.billing.usd_pricing import RateObservation
from apps.billing.views import _reconcile_verified_payment
from apps.billing.workspace_entitlements import (
    WorkspacePlanUnavailable,
    can_invite,
    effective_resource_plan,
    workspace_plan_features,
    workspace_project_allowance,
)
from apps.controlplane.go_inbound_sync import seal_managed_source_projection
from apps.controlplane.models import BillingRecord
from apps.controlplane.passwordless import verified_user
from apps.ingress.models import EventRoute, IncomingSource
from apps.projects.creation import create_project
from apps.webhooks.models import Account, Endpoint, Project, UsageMonthly
from tests.project_fixtures import create_test_project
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
            cursor.execute((ROOT / "dataplane/event_plan_financial_reconciliation.sql").read_text())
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
        for project_id in Project.objects.filter(
            account_id=purchase.workspace_id,is_active=True,
            environment=Project.Environment.PRODUCTION,
        ).values_list("pk",flat=True):
            Project.objects.filter(pk=project_id,django_admission_epoch__isnull=True).update(
                django_admission_epoch=uuid4(),
            )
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
                       authority_until=least(clock_timestamp()+interval '90 seconds',period_ends_at)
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

    def _activate_free(self):
        with patch("apps.billing.event_plan_free.free_period_runtime_ready",return_value=True):
            return activate_free_period(
                workspace_id=self.project.account_id,target_id=self.target,
                runtime_manifest_digest="b"*64,
            )

    def test_versioned_free_calendar_credit_boundary_and_paid_transition(self):
        destination=Endpoint.objects.create(
            project=self.project,name="Free funded backlog",
            url="https://example.invalid/free-funded",
        )
        period=self._activate_free()
        self.assertEqual((period.units,period.project_limit,period.retention_days,
                          period.payload_policy),
                         (50000,1,7,"payload-64kib-v1"))
        self.assertEqual(period.calendar_month,timezone.now().date().replace(day=1))
        self.assertEqual(period.period_starts_at.day,1)
        self.assertEqual(period.period_ends_at.day,1)
        self.assertFalse(legacy_intake_allowed(self.project.account_id))
        self.assertFalse(legacy_purchase_allowed(self.project.account_id))
        self.assertEqual(workspace_project_allowance(self.project.account_id).limit,1)
        self.assertEqual(self._activate_free().pk,period.pk)
        receipt=uuid4()
        self.assertEqual(self.debit(receipt,size=65537),("payload-64kib-v1",2,False))
        self.assertEqual(self.debit(receipt,size=65537),("payload-64kib-v1",2,True))
        self.assertEqual(self.debit(size=262144),("payload-64kib-v1",4,False))
        self.assertEqual(self.debit(size=0),("payload-64kib-v1",1,False))
        with self.assertRaises(DatabaseError):
            self.debit(size=262145)
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT lot_id FROM hookstride_data.event_plan_meter_lots WHERE free_period_id=%s",
                (period.pk,),
            )
            lot=cursor.fetchone()[0]
            # Existing synthetic funded backlog from the exact meter receipt;
            # the common actual HTTP acceptance witness is tested separately.
            cursor.execute(
                "INSERT INTO hookstride_data.destinations(project_id,id) VALUES(%s,%s)",
                (self.project.pk,destination.pk),
            )
            cursor.execute(
                """INSERT INTO hookstride_data.events
                   (id,project_id,destination_id,event_type,payload)
                   VALUES(%s,%s,%s,'fixture.free.funded','{"funded":true}')""",
                (receipt,self.project.pk,destination.pk),
            )
            cursor.execute(
                 "INSERT INTO hookstride_data.delivery_outbox"
                "(event_id,scope_project,scope_destination) "
                "VALUES(%s,%s,%s)",(receipt,self.project.pk,destination.pk),
            )
        for index in range(12498):
            if index%500==0:
                with connection.cursor() as cursor:
                    cursor.execute(
                        """UPDATE hookstride_data.event_plan_meter_lots
                           SET authority_until=least(clock_timestamp()+interval '100 seconds',
                                                     period_ends_at)
                           WHERE lot_id=%s""",(lot,),
                    )
            self.assertEqual(self.debit(),("payload-64kib-v1",4,False))
        self.assertEqual(self.debit(size=1),("payload-64kib-v1",1,False))
        self.assertEqual(self.consumed(lot),50000)
        self.assertEqual(self._activate_free().pk,period.pk)
        self.assertEqual(self.debit(receipt,size=65537),("payload-64kib-v1",2,True))
        with self.assertRaises(DatabaseError):
            self.debit(size=1)
        with self.assertRaises(DatabaseError),connection.cursor() as cursor:
            cursor.execute(
                "UPDATE hookstride_data.event_plan_meter_lots SET sealed_at=clock_timestamp() "
                "WHERE lot_id=%s",
                (lot,),
            )
        purchase=self.make_purchase()
        with patch("apps.billing.event_plan_runtime.activation_runtime_ready",return_value=True):
            purchase=activate_paid_event_plan(
                workspace_id=self.project.account_id,purchase_id=purchase.pk,target_id=self.target,
            )
        period.refresh_from_db()
        self.assertEqual((period.seal_reason,period.consumed,period.transition_purchase_id),
                         ("paid_transition",50000,purchase.pk))
        self.assertIsNotNone(period.sealed_at)
        with self.assertRaises(GoEscrowConflict):
            self._activate_free()
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT count(*) FROM hookstride_data.delivery_outbox WHERE event_id=%s",(receipt,),
            )
            self.assertEqual(cursor.fetchone()[0],1)
            cursor.execute(
                "SELECT count(*) FROM hookstride_data.event_plan_meter_receipts "
                "WHERE receipt_id=%s",(receipt,),
            )
            self.assertEqual(cursor.fetchone()[0],1)
        with self.assertRaises(DatabaseError),connection.cursor() as cursor:
            cursor.execute(
                """INSERT INTO hookstride_data.workspace_intake_grants
                   (workspace_id,month,allocated,expires_at,allocation_id,allocation_epoch)
                   VALUES(%s,%s,1,clock_timestamp()+interval '1 day',%s,1)""",
                (self.project.account_id,period.calendar_month,uuid4()),
            )

    def test_versioned_free_refuses_current_written_commercial_agreement(self):
        from apps.billing.models import WorkspaceEnterpriseContract

        WorkspaceEnterpriseContract.objects.create(
            workspace_id=self.project.account_id, reference="free-manual-scope-fixture",
            valid_from=timezone.now()-timedelta(minutes=1),
            valid_until=timezone.now()+timedelta(days=30),
        )
        with self.assertRaisesMessage(
            DatabaseError, "Prior versioned authority requires reconciliation",
        ):
            self._activate_free()
        self.project.refresh_from_db()
        self.assertIsNone(self.project.django_admission_epoch)
        self.assertFalse(EventPlanFreePeriod.objects.filter(
            workspace_id=self.project.account_id,
        ).exists())

    def test_versioned_free_refuses_current_legacy_usage_without_fence_or_reset(self):
        month=timezone.now().date().replace(day=1)
        usage=UsageMonthly.objects.create(project=self.project,period_start=month,events_ingested=3)
        with self.assertRaises(DatabaseError):
            self._activate_free()
        usage.refresh_from_db()
        self.assertEqual(usage.events_ingested,3)
        self.project.refresh_from_db()
        self.assertIsNone(self.project.django_admission_epoch)
        self.assertFalse(EventPlanFreePeriod.objects.filter(
            workspace_id=self.project.account_id,
        ).exists())

    def test_versioned_free_refuses_already_reconciled_current_legacy_grant(self):
        subscription,old=self.legacy_balance()
        self.assertEqual(old.consumed,3)
        with self.assertRaises(DatabaseError):
            self._activate_free()
        old.refresh_from_db()
        subscription.refresh_from_db()
        self.assertEqual(old.consumed,3)
        self.assertEqual(subscription.metadata["flex_credits"],5)
        self.assertFalse(EventPlanFreePeriod.objects.filter(
            workspace_id=self.project.account_id,
        ).exists())

    def _past_calendar_month(self):
        return (timezone.now().date().replace(day=1)-timedelta(days=1)).replace(day=1)

    def test_versioned_free_refuses_orphan_historical_target_grant(self):
        month=self._past_calendar_month()
        orphan=uuid4()
        with connection.cursor() as cursor:
            cursor.execute(
                """INSERT INTO hookstride_data.workspace_intake_grants
                   (workspace_id,month,allocated,expires_at,allocation_id,allocation_epoch,
                    sealed_at)
                   VALUES(%s,%s,50000,clock_timestamp()-interval '1 day',%s,1,clock_timestamp())""",
                (self.project.account_id,month,orphan),
            )
        with self.assertRaisesMessage(
                DatabaseError,"Historical calendar reconciliation differs",
            ):
            self._activate_free()
        self.project.refresh_from_db()
        self.assertIsNone(self.project.django_admission_epoch)
        self.assertFalse(EventPlanFreePeriod.objects.filter(
            workspace_id=self.project.account_id,
        ).exists())

    def test_versioned_free_historical_usage_exact_both_directions(self):
        month=self._past_calendar_month()
        old=WorkspaceGoAllocation.objects.create(
            workspace_id=self.project.account_id,subscription=self.project.subscription,
            target_id=self.target,epoch=1,month=month,source=WorkspaceGoAllocation.Source.TEAM,
            expires_at=timezone.now()+timedelta(hours=1),units=250000,
            project_ids=[str(self.project.pk)],
        )
        with connection.cursor() as cursor:
            cursor.execute(
                """INSERT INTO hookstride_data.workspace_intake_grants
                   (workspace_id,month,allocated,expires_at,allocation_id,allocation_epoch)
                   VALUES(%s,%s,%s,%s,%s,%s)""",
                (old.workspace_id,old.month,old.units,old.expires_at,old.pk,old.epoch),
            )
            cursor.execute(
                "INSERT INTO hookstride_data.workspace_intake_grant_projects"
                "(allocation_id,project_id) VALUES(%s,%s)",(old.pk,self.project.pk),
            )
            cursor.execute(
                "INSERT INTO hookstride_data.monthly_usage(project_id,month,accepted) "
                "VALUES(%s,%s,3)",
                (self.project.pk,month),
            )
            cursor.execute(
                "UPDATE hookstride_data.workspace_intake_grants SET sealed_at=clock_timestamp() "
                "WHERE allocation_id=%s RETURNING sealed_at",(old.pk,),
            )
            sealed=cursor.fetchone()[0]
        _settle(old.workspace_id,old.pk,3,{str(self.project.pk):3},observed_at=sealed)
        source=UsageMonthly.objects.get(project=self.project,period_start=month)
        self.assertEqual(source.go_events_ingested,3)
        for mismatch in (2,4):
            source.go_events_ingested=mismatch
            source.save(update_fields=["go_events_ingested"])
            with self.assertRaisesMessage(
                DatabaseError,"Historical calendar reconciliation differs",
            ):
                self._activate_free()
            source.refresh_from_db()
            self.assertEqual(source.go_events_ingested,mismatch)
        source.go_events_ingested=3
        source.save(update_fields=["go_events_ingested"])
        period=self._activate_free()
        self.assertEqual(period.units,50000)
        source.refresh_from_db()
        self.assertEqual(source.go_events_ingested,3)
        old.refresh_from_db()
        self.assertEqual(old.consumed,3)

    def test_versioned_free_prior_source_only_zero_is_not_a_second_grant(self):
        month=self._past_calendar_month()
        old=WorkspaceGoAllocation.objects.create(
            workspace_id=self.project.account_id,
            epoch=1,month=month,source=WorkspaceGoAllocation.Source.FREE,
            expires_at=timezone.now()-timedelta(days=1),units=50000,
            project_ids=[str(self.project.pk)],
        )
        _settle(old.workspace_id,old.pk,0,{})
        old.refresh_from_db()
        self.assertIsNone(old.target_id)
        self.assertEqual(old.consumed,0)
        self.assertEqual(old.project_usage,{})
        self.assertIsNotNone(old.usage_observed_at)
        period=self._activate_free()
        self.assertEqual(period.units,50000)
        with connection.cursor() as cursor:
            cursor.execute("SELECT count(*) FROM hookstride_data.workspace_intake_grants")
            self.assertEqual(cursor.fetchone()[0],0)

    def _new_scope_project(self,index):
        project=create_project(
            account_id=self.project.account_id,name=f"Publisher project {index}",
            slug=f"publisher-{index}",
        )
        self.assertIsNotNone(project.django_admission_epoch)
        with connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO hookstride_data.projects(id,config_expires_at) "
                "VALUES(%s,clock_timestamp()+interval '2 hours')",(project.pk,),
            )
            cursor.execute(
                "INSERT INTO hookstride_data.workspace_intake_projects(project_id,workspace_id) "
                "VALUES(%s,%s)",
                (project.pk,self.project.account_id),
            )
        return project

    @contextmanager
    def _scope_publisher(self, *, reuse=False):
        with connection.cursor() as cursor:
            if reuse:
                # Only this disposable fixture reuses its exact already
                # installed schema; prior restricted login was removed.
                cursor.execute("DELETE FROM hookstride_data.event_plan_scope_publisher_runtime")
            else:
                cursor.execute((ROOT/"dataplane/event_plan_scope_publisher.sql").read_text())
            cursor.execute(
                "CREATE ROLE event_plan_scope_publisher_fixture LOGIN NOINHERIT "
                "PASSWORD 'synthetic-event-plan-scope-publisher'",
            )
        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    "GRANT USAGE ON SCHEMA hookstride_data TO event_plan_scope_publisher_fixture",
                )
                cursor.execute(
                    "GRANT EXECUTE ON FUNCTION hookstride_data.refresh_event_plan_lot_scope"
                    "(uuid,uuid,uuid) TO event_plan_scope_publisher_fixture",
                )
                cursor.execute(
                    """INSERT INTO hookstride_data.event_plan_scope_publisher_runtime
                       VALUES(true,'event_plan_scope_publisher_fixture'::regrole::oid,%s,%s,
                              clock_timestamp()+interval '100 seconds')""",
                    (self.target,"b"*64),
                )
            cfg=connection.settings_dict
            dsn=make_conninfo(
                host=cfg["HOST"],port=cfg["PORT"],dbname=cfg["NAME"],
                user="event_plan_scope_publisher_fixture",
                password="synthetic-event-plan-scope-publisher",
                sslmode="disable",
            )
            with connect(dsn,autocommit=True) as publisher:
                yield publisher
        finally:
            with connection.cursor() as cursor:
                cursor.execute("DROP OWNED BY event_plan_scope_publisher_fixture")
                cursor.execute("DROP ROLE event_plan_scope_publisher_fixture")

    def _publish_scope(self,publisher,lot,workspace=None):
        return publisher.execute(
            "SELECT hookstride_data.refresh_event_plan_lot_scope(%s,%s,%s)",
            (workspace or self.project.account_id,self.target,lot),
        ).fetchone()[0]

    def test_financial_scope_churn_compact_historical_summary(self):
        purchase=self.make_purchase()
        with transaction.atomic():
            self.stamp_fixture_activation(purchase)
            lot=self.publish_fixture_lot(purchase)
        project=self.project
        with self._scope_publisher() as publisher:
            for index in range(51):
                if index:
                    Project.objects.filter(pk=project.pk).update(is_active=False)
                    project=self._new_scope_project(index)
                if index%10==0:
                    with connection.cursor() as cursor:
                        cursor.execute(
                            """UPDATE hookstride_data.event_plan_scope_publisher_runtime
                               SET authority_until=clock_timestamp()+interval '100 seconds'""",
                        )
                self.assertGreater(self._publish_scope(publisher,lot),timezone.now())
                self.assertEqual(
                    self.debit(size=1,project=project.pk),("payload-64kib-v1",1,False),
                )
        with transaction.atomic():
            revoke_event_plan_purchase(purchase.record)
        from apps.billing.versioned_lifecycle import reconcile_terminal

        self.assertEqual(reconcile_terminal(self.target),(1,0))
        row=EventPlanLotReconciliation.objects.get(pk=lot)
        self.assertEqual(row.project_usage,{
            "format":"immutable-target-project-usage-v1","lot_id":str(lot),
            "history_projects":51,"charged_projects":51,"units":51,
        })
        self.assertEqual(row.consumed,51)
        with connection.cursor() as cursor:
            cursor.execute(
                """SELECT count(*),sum(units) FROM hookstride_data.event_plan_lot_project_usage
                   WHERE lot_id=%s""",(lot,),
            )
            self.assertEqual(cursor.fetchone(),(51,51))
            cursor.execute(
                "SELECT count(*) FROM hookstride_data.event_plan_meter_current_projects "
                "WHERE lot_id=%s",
                (lot,),
            )
            self.assertEqual(cursor.fetchone()[0],1)

    def test_publisher_archived_purchase_project_preserves_workspace_credits(self):
        purchase=self.make_purchase()
        with transaction.atomic():
            self.stamp_fixture_activation(purchase)
            lot=self.publish_fixture_lot(purchase)
        original_receipt=uuid4()
        self.assertEqual(self.debit(original_receipt,size=65537),("payload-64kib-v1",2,False))
        with self.assertRaises(ProtectedError):
            self.project.delete()
        Project.objects.filter(pk=self.project.pk).update(is_active=False)
        subscription=purchase.record.subscription
        subscription.status="inactive"
        subscription.save(update_fields=["status"])
        replacement=self._new_scope_project(1)
        with self._scope_publisher() as publisher:
            with self.assertRaises(Error) as wrong_scope:
                self._publish_scope(publisher,lot,uuid4())
            self.assertEqual(wrong_scope.exception.sqlstate,"HSB02")
            with connection.cursor() as cursor:
                cursor.execute(
                    "GRANT SELECT ON hookstride_data.event_plan_meter_current_projects "
                    "TO event_plan_scope_publisher_fixture",
                )
            try:
                with self.assertRaises(Error) as drift:
                    self._publish_scope(publisher,lot)
                self.assertEqual(drift.exception.sqlstate,"HSB02")
            finally:
                with connection.cursor() as cursor:
                    cursor.execute(
                        "REVOKE SELECT ON hookstride_data.event_plan_meter_current_projects "
                        "FROM event_plan_scope_publisher_fixture",
                    )
            with connection.cursor() as cursor:
                cursor.execute("CREATE SCHEMA versioned_publisher_other_fixture")
                cursor.execute("CREATE TABLE versioned_publisher_other_fixture.data(value integer)")
                cursor.execute("CREATE SEQUENCE versioned_publisher_other_fixture.seq")
                cursor.execute(
                    "CREATE FUNCTION versioned_publisher_other_fixture.fn() RETURNS integer "
                    "LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog AS 'SELECT 1'",
                )
                cursor.execute(
                    "REVOKE EXECUTE ON FUNCTION versioned_publisher_other_fixture.fn() FROM PUBLIC",
                )
            try:
                for grant,revoke in (
                    (
                        "GRANT SELECT (value) ON versioned_publisher_other_fixture.data "
                        "TO event_plan_scope_publisher_fixture",
                        "REVOKE SELECT (value) ON versioned_publisher_other_fixture.data "
                        "FROM event_plan_scope_publisher_fixture",
                    ),
                    (
                        "GRANT USAGE ON SEQUENCE versioned_publisher_other_fixture.seq "
                        "TO event_plan_scope_publisher_fixture",
                        "REVOKE USAGE ON SEQUENCE versioned_publisher_other_fixture.seq "
                        "FROM event_plan_scope_publisher_fixture",
                    ),
                    (
                        "GRANT EXECUTE ON FUNCTION versioned_publisher_other_fixture.fn() "
                        "TO event_plan_scope_publisher_fixture",
                        "REVOKE EXECUTE ON FUNCTION versioned_publisher_other_fixture.fn() "
                        "FROM event_plan_scope_publisher_fixture",
                    ),
                    (
                        "GRANT CREATE ON SCHEMA versioned_publisher_other_fixture "
                        "TO event_plan_scope_publisher_fixture",
                        "REVOKE CREATE ON SCHEMA versioned_publisher_other_fixture "
                        "FROM event_plan_scope_publisher_fixture",
                    ),
                ):
                    with connection.cursor() as cursor:
                        cursor.execute(grant)
                    with self.assertRaises(Error) as drift:
                        self._publish_scope(publisher,lot)
                    self.assertEqual(drift.exception.sqlstate,"HSB02")
                    with connection.cursor() as cursor:
                        cursor.execute(revoke)
            finally:
                with connection.cursor() as cursor:
                    cursor.execute("DROP SCHEMA versioned_publisher_other_fixture CASCADE")
            with connection.cursor() as cursor:
                cursor.execute(
                    "REVOKE EXECUTE ON FUNCTION hookstride_data.refresh_event_plan_lot_scope"
                    "(uuid,uuid,uuid) FROM event_plan_scope_publisher_fixture",
                )
            with self.assertRaises(Error) as revoked:
                self._publish_scope(publisher,lot)
            self.assertEqual(revoked.exception.sqlstate,"42501")
            with connection.cursor() as cursor:
                cursor.execute(
                    "GRANT EXECUTE ON FUNCTION hookstride_data.refresh_event_plan_lot_scope"
                    "(uuid,uuid,uuid) TO event_plan_scope_publisher_fixture",
                )
            self.assertGreater(self._publish_scope(publisher,lot),timezone.now())
        self.assertEqual(workspace_project_allowance(self.project.account_id).plan,"flex")
        with self.assertRaises(DatabaseError):
            self.debit()
        self.assertEqual(self.debit(size=65537,project=replacement.pk),("payload-64kib-v1",2,False))
        self.assertEqual(self.consumed(lot),4)
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT project_id FROM hookstride_data.event_plan_meter_current_projects "
                "WHERE lot_id=%s",
                (lot,),
            )
            self.assertEqual(cursor.fetchall(),[(replacement.pk,)])
            cursor.execute(
                "SELECT project_id FROM hookstride_data.event_plan_meter_projects WHERE lot_id=%s",
                (lot,),
            )
            self.assertEqual({row[0] for row in cursor.fetchall()},{self.project.pk,replacement.pk})
            cursor.execute(
                "SELECT project_id,units FROM hookstride_data.event_plan_meter_receipts "
                "WHERE receipt_id=%s",
                (original_receipt,),
            )
            self.assertEqual(cursor.fetchone(),(self.project.pk,2))

    def test_publisher_team_and_flex_share_effective_plan_not_additive_limits(self):
        team=self.make_purchase("team",250_000)
        with transaction.atomic():
            self.stamp_fixture_activation(team)
            team_lot=self.publish_fixture_lot(team)
        projects=[self._new_scope_project(index) for index in range(4)]
        with self._scope_publisher() as publisher:
            self.assertGreater(self._publish_scope(publisher,team_lot),timezone.now())
            self.assertEqual(workspace_project_allowance(self.project.account_id).limit,10)
            flex=self.make_purchase()
            with patch(
                "apps.billing.event_plan_runtime.activation_runtime_ready",return_value=True,
            ):
                flex=activate_paid_event_plan(
                    workspace_id=self.project.account_id,purchase_id=flex.pk,target_id=self.target,
                )
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT lot_id FROM hookstride_data.event_plan_meter_lots WHERE purchase_id=%s",
                    (flex.pk,),
                )
                flex_lot=cursor.fetchone()[0]
                cursor.execute(
                    "SELECT count(*) FROM hookstride_data.event_plan_meter_current_projects "
                    "WHERE lot_id=%s",
                    (flex_lot,),
                )
                self.assertEqual(cursor.fetchone()[0],5)
            self.assertEqual(self.debit(size=65537,project=projects[3].pk),
                             ("payload-64kib-v1",2,False))
            self.assertEqual(self.consumed(team_lot),2)
            self.assertEqual(self.consumed(flex_lot),0)
            with transaction.atomic():
                revoke_event_plan_purchase(team.record)
            with self.assertRaises(Error):
                self._publish_scope(publisher,flex_lot)
            with self.assertRaises(DatabaseError):
                self.debit(size=65537,project=projects[0].pk)
            Project.objects.filter(pk__in=[p.pk for p in projects[2:]]).update(is_active=False)
            self.assertGreater(self._publish_scope(publisher,flex_lot),timezone.now())
            self.assertEqual(self.debit(size=65537,project=projects[0].pk),
                             ("payload-64kib-v1",2,False))
            self.assertEqual(self.consumed(flex_lot),2)
            self.assertEqual(self.consumed(team_lot),2)
            with transaction.atomic():
                revoke_event_plan_purchase(flex.record)
            unavailable=workspace_project_allowance(self.project.account_id)
            self.assertFalse(unavailable.available)
            self.assertFalse(unavailable.can_create)
            self.assertIsNone(unavailable.as_dict()["plan"])
            self.assertIsNone(unavailable.as_dict()["active_project_limit"])
            self.assertEqual(unavailable.as_dict()["code"],"WORKSPACE_PLAN_UNAVAILABLE")
            with self.assertRaises(WorkspacePlanUnavailable):
                effective_resource_plan(self.project.account_id)
            self.assertFalse(workspace_plan_features(self.project.account_id)["available"])
            with self.assertRaises(WorkspacePlanUnavailable):
                self._new_scope_project(10)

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
        dashboard=self.client.get(f"/control/v2/projects/{self.project.pk}/allowance/",secure=True)
        self.assertEqual(dashboard.status_code,200,dashboard.data)
        balance=dashboard.data["allowance"]
        self.assertEqual(balance["schema_version"],2)
        self.assertEqual(balance["effective_plan"],"team")
        self.assertIsNone(balance["event_quota"])
        self.assertIsNone(balance["events_remaining"])
        self.assertIsNone(balance["workspace_monthly_events"])
        self.assertEqual(
            {row["policy"]:(row["allocated"],row["consumed"],row["remaining"])
             for row in balance["versioned_balance"]["balances"]},
            {"event-v1":(5,0,5),"payload-64kib-v1":(250000,4,249996)},
        )
        self.assertTrue(balance["versioned_balance"]["available"])
        # The partial target fixture has no actual commissioned runtime;
        # real separate unit balances do not imply ready live admission.
        self.assertFalse(balance["versioned_balance"]["runtime_available"])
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
            self.assertRaisesMessage(DatabaseError,"event plan publication scope unavailable"),
            transaction.atomic(),
        ):
            self.stamp_fixture_activation(purchase)
            self.publish_fixture_lot(purchase)
        purchase.refresh_from_db()
        self.assertIsNone(purchase.activated_at)
        self.project.refresh_from_db()
        sibling.refresh_from_db()
        self.assertIsNone(self.project.django_admission_epoch)
        self.assertIsNone(sibling.django_admission_epoch)
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT count(*) FROM hookstride_data.event_plan_meter_lots WHERE purchase_id=%s",
                (purchase.pk,),
            )
            self.assertEqual(cursor.fetchone()[0],0)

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

    def _reconcile_lot(self,lot):
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT hookstride_data.reconcile_event_plan_lot(%s,%s,%s)",
                (self.project.account_id,self.target,lot),
            )
            return cursor.fetchone()[0]

    def test_financial_revoked_pack_and_unexpired_team_are_exact(self):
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

    def _run_restricted_inbound(self, mode, lot_id):
        from apps.ingress.models import ReferenceBinding
        runner=os.environ.get("HOOKSTRIDE_VERSIONED_INBOUND_TEST_BINARY")
        self.assertTrue(runner and Path(runner).is_file())
        encryption_key=b"b"*32
        secret="synthetic-versioned-custom-source-secret"
        provider=mode.removeprefix("provider-") if mode.startswith("provider-") else "custom"
        signing_secret=(
            "whsec_"+base64.b64encode(b"c"*32).decode()
            if provider in {"standard_webhooks","resend"} else secret
        )
        event_pattern=(
            f"{provider}.event" if provider in {"shopify","gitbucket","github"}
            else "fixture.fanout"
        )
        foreign_owner=verified_user(
            email=f"versioned-inbound-foreign-{uuid4()}@example.invalid",
            workspace_name="Foreign inbound fixture",
        )
        foreign_project=create_test_project(foreign_owner)
        with override_settings(
            WEBHOOK_INGRESS_ENCRYPTION_KEY=base64.b64encode(encryption_key).decode(),
            GO_NATIVE_SOURCE_PREVIEW_PROVIDER="gitbucket" if provider=="gitbucket" else "",
            GO_INBOUND_ORIGIN="https://api-dev.hookstride.com",
        ):
            source=IncomingSource.objects.create(
                project=self.project,name="Scoped managed provider",provider=provider,
                go_managed=provider!="shopify",signing_secret=signing_secret,
                **({"routing":"reference","reference_path":"data.reference"}
                   if mode=="reference" else {}),
            )
            foreign_source=IncomingSource.objects.create(
                project=foreign_project,name="Other Custom",provider="custom",
                go_managed=True,signing_secret=secret,
            )
            endpoints=[Endpoint.objects.create(
                project=self.project,name=f"Versioned inbound {index}",
                url="" if mode in ("polling","hold-inbound") and index==1 else f"https://example.invalid/inbound/{index}",
                transport="polling" if mode in ("polling","hold-inbound") and index==1 else "http",
                **({"auto_replay_epoch":None,"auto_replay_preference":False}
                   if mode in ("polling","hold-inbound") and index==1 else {}),
            ) for index in range(2)]
            binding=None
            if mode=="reference":
                binding=ReferenceBinding.objects.create(
                    source=source,endpoint=endpoints[0],reference="buyer-a",
                )
            for index, endpoint in enumerate(endpoints):
                if mode=="reference":
                    continue
                if mode=="advanced" or (mode=="hold-inbound" and index==0):
                    from apps.ingress.route_conditions import condition_signature

                    conditions=(
                        {"mode":"all","rules":[{"path":"n","op":"eq","value":index+1},
                           {"path":"nullable","op":"exists"}]}
                        if mode=="advanced" else
                        {"mode":"all","rules":[{"path":"id","op":"exists"}]}
                    )
                    EventRoute.objects.create(
                        source=source,endpoint=endpoint,event_pattern="",
                        condition_pattern=event_pattern,conditions=conditions,
                        condition_signature=condition_signature(conditions),
                    )
                else:
                    EventRoute.objects.create(
                        source=source,endpoint=endpoint,event_pattern=event_pattern,
                    )
            if mode=="expiry":
                EventRoute.objects.create(
                    source=source,endpoint=endpoints[0],event_pattern="fixture.expiry",
                )
            references=set()
            sealed,revisions=seal_managed_source_projection(
                self.project.pk,encryption_key,fleet=True,trusted_reference_ids=references,
            )
            if mode=="reference":
                self.assertEqual(references,{source.pk})
            foreign_sealed,foreign_revisions=seal_managed_source_projection(
                foreign_project.pk,encryption_key,fleet=True,
            )
        snapshot=dict(sealed)[source.pk]
        foreign_snapshot=dict(foreign_sealed)[foreign_source.pk]
        foreign_destination=uuid4()
        polling_consumer=uuid4()
        poll_key=hashlib.sha256(b"synthetic-inbound-versioned-poller").digest()
        activation,foreign_activation=uuid4(),uuid4()
        with connection.cursor() as cursor:
            cursor.execute((ROOT/"dataplane/versioned_outbound_acceptance_witness.sql").read_text())
            for filename in (
                "polling_control_authority.sql","polling_runtime_authority.sql",
                "polling_role_readiness.sql","polling_lease_schema.sql","polling_leases.sql",
                "polling_projection.sql","event_plan_polling.sql",
            ):
                cursor.execute((ROOT/"dataplane"/filename).read_text())
            cursor.execute((ROOT/"dataplane/event_plan_holds.sql").read_text())
            cursor.execute((ROOT/"dataplane/event_plan_outbound_acceptance.sql").read_text())
            cursor.execute((ROOT/"dataplane/event_plan_funded_retention.sql").read_text())
            cursor.execute((ROOT/"dataplane/event_plan_delivery_prune.sql").read_text())
            cursor.execute((ROOT/"dataplane/event_plan_inbound_acceptance.sql").read_text())
            cursor.execute((ROOT/"dataplane/event_plan_inbound_holds.sql").read_text())
            cursor.execute(
                "INSERT INTO hookstride_data.projects(id,config_expires_at) "
                "VALUES(%s,clock_timestamp()+interval '2 hours')",(foreign_project.pk,),
            )
            cursor.execute(
                "INSERT INTO hookstride_data.workspace_intake_projects "
                "(project_id,workspace_id) VALUES(%s,%s)",
                (foreign_project.pk,foreign_project.account_id),
            )
            if mode in ("polling","hold-inbound"):
                cursor.execute(
                    "ALTER TABLE hookstride_data.destinations "
                    "DROP CONSTRAINT go_destination_http_transport_only",
                )
            for endpoint in endpoints:
                cursor.execute(
                    "INSERT INTO hookstride_data.destinations(project_id,id,transport) "
                    "VALUES(%s,%s,%s)",
                    (self.project.pk,endpoint.pk,endpoint.transport),
                )
            if mode in ("polling","hold-inbound"):
                pull=endpoints[1].pk
                cursor.execute(
                    """INSERT INTO hookstride_data.polling_streams
                       (project_id,destination_id,consumer_group_limit) VALUES(%s,%s,3)""",
                    (self.project.pk,pull),
                )
                cursor.execute(
                    """INSERT INTO hookstride_data.polling_consumers
                       (project_id,destination_id,id,name) VALUES(%s,%s,%s,'isolated poller')""",
                    (self.project.pk,pull,polling_consumer),
                )
                cursor.execute(
                    """INSERT INTO hookstride_data.polling_credentials
                       (digest,project_id,destination_id,consumer_id,can_read,can_ack,expires_at)
                       VALUES(%s,%s,%s,%s,true,true,clock_timestamp()+interval '1 hour')""",
                    (poll_key,
                     self.project.pk,pull,polling_consumer),
                )
                cursor.execute(
                    "CREATE ROLE event_plan_polling_fixture LOGIN NOINHERIT "
                    "PASSWORD 'synthetic-event-plan-polling'",
                )
                cursor.execute(
                    "GRANT USAGE ON SCHEMA hookstride_data TO event_plan_polling_fixture",
                )
                for grant in (
                    "GRANT EXECUTE ON FUNCTION hookstride_data.polling_lease_runtime_ready(uuid) "
                    "TO event_plan_polling_fixture",
                    "GRANT EXECUTE ON FUNCTION hookstride_data.poll_runtime_lease_batch"
                    "(bytea,uuid,uuid,uuid,integer,integer) TO event_plan_polling_fixture",
                    "GRANT EXECUTE ON FUNCTION hookstride_data.poll_runtime_lease_ack"
                    "(bytea,uuid,uuid,uuid,uuid,bigint) TO event_plan_polling_fixture",
                ):
                    cursor.execute(grant)
            cursor.execute(
                "INSERT INTO hookstride_data.destinations(project_id,id) VALUES(%s,%s)",
                (foreign_project.pk,foreign_destination),
            )
            for row,activated,encrypted,revision in (
                (source,activation,snapshot,revisions[source.pk]),
                (foreign_source,foreign_activation,foreign_snapshot,
                 foreign_revisions[foreign_source.pk]),
            ):
                cursor.execute(
                    """INSERT INTO hookstride_data.managed_inbound_authority
                       (project_id,activation_id,expires_at)
                       VALUES(%s,%s,clock_timestamp()+interval '100 seconds')""",
                    (row.project_id,activated),
                )
                cursor.execute(
                    """INSERT INTO hookstride_data.inbound_source_configs
                       (id,project_id,config,expires_at,control_revision)
                       VALUES(%s,%s,%s,clock_timestamp()+interval '100 seconds',%s)""",
                    (row.pk,row.project_id,encrypted,revision),
                )
            if mode=="reference":
                from apps.controlplane.go_inbound_sync import sync_trusted_reference_generation

                self.assertTrue(sync_trusted_reference_generation(
                    cursor,self.project.pk,{source.pk},{source.pk},
                ))
            cursor.execute(
                """INSERT INTO hookstride_data.event_plan_inbound_source_projection
                   (source_id,project_id,workspace_id,target_id,lot_id,activation_id,provider,
                    source_revision,snapshot_sha256,expires_at)
                   VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,
                          clock_timestamp()+interval '100 seconds')""",
                (source.pk,self.project.pk,self.project.account_id,self.target,lot_id,activation,
                 provider,revisions[source.pk],hashlib.sha256(snapshot).digest()),
            )
            cursor.execute(
                "CREATE ROLE event_plan_inbound_fixture LOGIN NOINHERIT "
                "PASSWORD 'synthetic-event-plan-inbound'",
            )
        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    "GRANT USAGE ON SCHEMA hookstride_data TO event_plan_inbound_fixture",
                )
                cursor.execute(
                    "GRANT EXECUTE ON FUNCTION hookstride_data.event_plan_inbound_snapshot"
                    "(uuid,uuid) TO event_plan_inbound_fixture",
                )
                cursor.execute(
                    "GRANT EXECUTE ON FUNCTION hookstride_data.event_plan_accept_inbound"
                    "(uuid,uuid,uuid,bytea,text,text,text,text[]) TO event_plan_inbound_fixture",
                )
                cursor.execute(
                    """INSERT INTO hookstride_data.event_plan_inbound_runtime
                       (singleton,login_oid,target_id,runtime_manifest_digest,authority_until)
                       VALUES(true,'event_plan_inbound_fixture'::regrole::oid,%s,%s,
                              clock_timestamp()+interval '100 seconds')""",
                    (self.target,"b"*64),
                )
                cursor.execute(
                    """UPDATE hookstride_data.event_plan_meter_lots
                       SET authority_until=clock_timestamp()+interval '100 seconds'
                       WHERE workspace_id=%s AND sealed_at IS NULL""",(self.project.account_id,),
                )
            cfg=connection.settings_dict
            self.assertEqual(cfg["NAME"],"test_hookstride_ci")
            dsn=make_conninfo(
                host=cfg["HOST"],port=cfg["PORT"],dbname=cfg["NAME"],
                user="event_plan_inbound_fixture",password="synthetic-event-plan-inbound",
                sslmode="disable",
            )

            if mode in ("polling","hold-inbound"):
                polling_dsn=make_conninfo(
                    host=cfg["HOST"],port=cfg["PORT"],dbname=cfg["NAME"],
                    user="event_plan_polling_fixture",password="synthetic-event-plan-polling",
                    sslmode="disable",
                )
                with connect(polling_dsn,autocommit=True) as poller:
                    self.assertEqual(poller.execute(
                        "SELECT hookstride_data.polling_lease_runtime_ready(%s)",(self.target,),
                    ).fetchone(),(True,))
                self.project.refresh_from_db()
                self.assertIsNotNone(self.project.django_admission_epoch)
                with connection.cursor() as cursor:
                    generation,admission,lease=1,uuid4(),uuid4()
                    cursor.execute(
                        """UPDATE hookstride_data.projects SET config_generation=%s,
                           polling_admission_epoch=%s,polling_lease_epoch=%s WHERE id=%s""",
                        (generation,admission,lease,self.project.pk),
                    )
                    cursor.execute(
                        """INSERT INTO hookstride_data.event_plan_polling_projection
                           (project_id,workspace_id,target_id,lot_id,runtime_manifest_digest,
                            config_generation,source_fence_epoch,admission_epoch,lease_epoch,
                            runtime_login_oid,group_limit,expires_at)
                           VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,
                             'event_plan_polling_fixture'::regrole::oid,3,
                             clock_timestamp()+interval '90 seconds')""",
                        (self.project.pk,self.project.account_id,self.target,lot_id,"b"*64,
                         generation,self.project.django_admission_epoch,admission,lease),
                    )
            original_receipt=""
            zero_receipt=""
            expired_receipt=""

            def invoke(test_mode):
                result=subprocess.run(
                    [runner,"-test.run","^TestVersionedInboundRestrictedHTTPS$","-test.v"],
                    timeout=50,check=False,capture_output=True,text=True,
                    env={
                        "PATH":os.defpath,"RUNNER_ENVIRONMENT":"github-hosted",
                        "HOOKSTRIDE_VERSIONED_INBOUND_TEST_DSN":dsn,
                        "HOOKSTRIDE_VERSIONED_INBOUND_SOURCE":str(source.pk),
                        "HOOKSTRIDE_VERSIONED_INBOUND_FOREIGN_SOURCE":str(foreign_source.pk),
                        "HOOKSTRIDE_VERSIONED_INBOUND_FOREIGN_DESTINATION":str(foreign_destination),
                        "HOOKSTRIDE_VERSIONED_INBOUND_MODE":test_mode,
                        "HOOKSTRIDE_VERSIONED_INBOUND_ORIGINAL_RECEIPT":original_receipt,
                        "HOOKSTRIDE_VERSIONED_INBOUND_ZERO_RECEIPT":zero_receipt,
                        "HOOKSTRIDE_VERSIONED_INBOUND_EXPIRED_RECEIPT":expired_receipt,
                    },
                )
                self.assertEqual(result.returncode,0,result.stdout[-4000:])
                self.assertIn("--- PASS: TestVersionedInboundRestrictedHTTPS",result.stdout)

            if mode=="hold-inbound":
                with connection.cursor() as cursor:
                    cursor.execute(
                        "CREATE ROLE event_plan_hold_worker_fixture LOGIN NOINHERIT "
                        "PASSWORD 'synthetic-event-plan-hold-worker'",
                    )
                    cursor.execute(
                        "GRANT USAGE ON SCHEMA hookstride_data TO event_plan_hold_worker_fixture",
                    )
                    for grant in (
                        "GRANT EXECUTE ON FUNCTION hookstride_data.process_event_plan_hold"
                        "(uuid,uuid,boolean) TO event_plan_hold_worker_fixture",
                        "GRANT EXECUTE ON FUNCTION hookstride_data.event_plan_hold_heartbeat"
                        "(uuid,text) TO event_plan_hold_worker_fixture",
                        "GRANT EXECUTE ON FUNCTION hookstride_data.event_plan_due_holds"
                        "(uuid,text,integer,boolean) TO event_plan_hold_worker_fixture",
                        "GRANT EXECUTE ON FUNCTION hookstride_data.event_plan_defer_hold"
                        "(uuid,uuid) TO event_plan_hold_worker_fixture",
                    ):
                        cursor.execute(grant)
                    cursor.execute(
                        """INSERT INTO hookstride_data.event_plan_hold_runtime
                           VALUES(true,%s,'event_plan_hold_worker_fixture'::regrole::oid,%s,
                                  clock_timestamp()-interval '1 second',
                                  clock_timestamp()+interval '10 minutes')""",
                        (self.target,"b"*64),
                    )
                    cursor.execute(
                        "UPDATE hookstride_data.credit_hold_runtime "
                        "SET workspace_items=3 WHERE singleton",
                    )
                worker_dsn=make_conninfo(
                    host=cfg["HOST"],port=cfg["PORT"],dbname=cfg["NAME"],
                    user="event_plan_hold_worker_fixture",
                    password="synthetic-event-plan-hold-worker",sslmode="disable",
                )

                def sweep(released=0,expired=0,deferred=0):
                    result=subprocess.run(
                        [runner,"-test.run","^TestVersionedHoldWorkerRestrictedSweep$","-test.v"],
                        timeout=30,check=False,capture_output=True,text=True,
                        env={
                            "PATH":os.defpath,"RUNNER_ENVIRONMENT":"github-hosted",
                            "HOOKSTRIDE_VERSIONED_HOLD_WORKER_TEST_DSN":worker_dsn,
                            "HOOKSTRIDE_VERSIONED_HOLD_TARGET":str(self.target),
                            "HOOKSTRIDE_VERSIONED_HOLD_RELEASED":str(released),
                            "HOOKSTRIDE_VERSIONED_HOLD_EXPIRED":str(expired),
                            "HOOKSTRIDE_VERSIONED_HOLD_DEFERRED":str(deferred),
                        },
                    )
                    self.assertEqual(result.returncode,0,result.stdout[-4000:])
                    self.assertIn("--- PASS: TestVersionedHoldWorkerRestrictedSweep",result.stdout)

                sweep()
            if mode=="new":
                with connection.cursor() as cursor:
                    cursor.execute(
                        "GRANT SELECT ON hookstride_data.inbound_source_configs "
                        "TO event_plan_inbound_fixture",
                    )
                try:
                    invoke("drift")
                finally:
                    with connection.cursor() as cursor:
                        cursor.execute(
                            "REVOKE SELECT ON hookstride_data.inbound_source_configs "
                            "FROM event_plan_inbound_fixture",
                        )
                with connection.cursor() as cursor:
                    cursor.execute("CREATE SCHEMA inbound_role_drift_fixture")
                    cursor.execute("CREATE TABLE inbound_role_drift_fixture.data(value integer)")
                    cursor.execute(
                        "GRANT SELECT (value) ON inbound_role_drift_fixture.data "
                        "TO event_plan_inbound_fixture",
                    )
                try:
                    invoke("drift")
                finally:
                    with connection.cursor() as cursor:
                        cursor.execute("DROP SCHEMA inbound_role_drift_fixture CASCADE")
            if mode=="expiry":
                with connection.cursor() as cursor:
                    cursor.execute(
                        """CREATE FUNCTION hookstride_data.fixture_delay_inbound()
                           RETURNS trigger LANGUAGE plpgsql AS $delay$
                           BEGIN
                               IF NEW.event_type='fixture.expiry' THEN
                                   PERFORM pg_sleep(3);
                               END IF;
                               RETURN NEW;
                           END;
                           $delay$"""
                    )
                    cursor.execute(
                        """CREATE TRIGGER fixture_delay_inbound BEFORE INSERT
                           ON hookstride_data.events FOR EACH ROW
                           EXECUTE FUNCTION hookstride_data.fixture_delay_inbound()"""
                    )
                cases=(
                    ("UPDATE hookstride_data.inbound_source_configs SET "
                     "expires_at=clock_timestamp()+interval '2 seconds' WHERE id=%s",source.pk),
                    ("UPDATE hookstride_data.managed_inbound_authority SET "
                     "expires_at=clock_timestamp()+interval '2 seconds' WHERE project_id=%s",
                     self.project.pk),
                    ("UPDATE hookstride_data.event_plan_meter_lots SET "
                     "authority_until=clock_timestamp()+interval '2 seconds' WHERE lot_id=%s",
                     lot_id),
                )
                for statement, identifier in cases:
                    with connection.cursor() as cursor:
                        for reset, params in (
                            ("UPDATE hookstride_data.inbound_source_configs SET "
                             "expires_at=clock_timestamp()+interval '100 seconds' WHERE id=%s",
                             (source.pk,)),
                            ("UPDATE hookstride_data.managed_inbound_authority SET "
                             "expires_at=clock_timestamp()+interval '100 seconds' "
                             "WHERE project_id=%s",
                             (self.project.pk,)),
                            ("UPDATE hookstride_data.event_plan_meter_lots SET "
                             "authority_until=clock_timestamp()+interval '100 seconds' "
                             "WHERE lot_id=%s",
                             (lot_id,)),
                        ):
                            cursor.execute(reset,params)
                        cursor.execute(statement,(identifier,))
                    invoke("expiry")
            else:
                invoke(mode)
            if mode=="reference":
                with connection.cursor() as cursor:
                    cursor.execute(
                        "SELECT id FROM hookstride_data.inbound_receipts "
                        "WHERE source_id=%s AND external_id='reference-one'",(source.pk,),
                    )
                    original_receipt=str(cursor.fetchone()[0])
                    cursor.execute(
                        "UPDATE hookstride_data.inbound_reference_bindings SET destination_id=%s "
                        "WHERE binding_id=%s",(endpoints[1].pk,binding.pk),
                    )
                invoke("reference-drift")
                with connection.cursor() as cursor:
                    cursor.execute(
                        "UPDATE hookstride_data.inbound_reference_bindings SET destination_id=%s "
                        "WHERE binding_id=%s",(endpoints[0].pk,binding.pk),
                    )
                    cursor.execute(
                        """INSERT INTO hookstride_data.inbound_reference_tombstones
                           (binding_id,project_id,source_id) VALUES(%s,%s,%s)""",
                        (binding.pk,self.project.pk,source.pk),
                    )
                    cursor.execute(
                        "DELETE FROM hookstride_data.inbound_reference_bindings "
                        "WHERE binding_id=%s",
                        (binding.pk,),
                    )
                invoke("reference-retired")
            if mode=="hold-inbound":
                with connection.cursor() as cursor:
                    cursor.execute(
                        """SELECT receipt_key,inbound_receipt_id,inbound_routed,items,state
                           FROM hookstride_data.event_plan_holds WHERE hold_kind='inbound'
                           ORDER BY accepted_at,id""",
                    )
                    held=cursor.fetchall()
                    self.assertEqual([(r[0],r[2],r[3],r[4]) for r in held],
                                     [("fanout-one",2,2,"held"),("zero-route",0,1,"held")])
                    original_receipt,zero_receipt=map(str,(held[0][1],held[1][1]))
                    cursor.execute(
                        "SELECT id FROM hookstride_data.events WHERE status='held_for_credits'",
                    )
                    held_events={r[0] for r in cursor.fetchall()}
                    self.assertEqual(len(held_events),2)
                    for query in (
                        "SELECT count(*) FROM hookstride_data.delivery_outbox",
                        "SELECT count(*) FROM hookstride_data.polling_items",
                    ):
                        cursor.execute(query)
                        self.assertEqual(cursor.fetchone()[0],0)
                    cursor.execute(
                        "SELECT count(*) FROM hookstride_data.event_plan_meter_receipts "
                        "WHERE kind='inbound'",
                    )
                    self.assertEqual(cursor.fetchone()[0],0)
                    cursor.execute(
                        "SELECT active_items,active_bytes FROM hookstride_data.credit_hold_runtime",
                    )
                    items,stored=cursor.fetchone()
                    self.assertEqual(items,3)
                    self.assertGreater(stored,0)
                sweep(deferred=2)
                second_purchase=self.make_purchase(units=100_000)
                with patch(
                    "apps.billing.event_plan_runtime.activation_runtime_ready",return_value=True,
                ):
                    activate_paid_event_plan(
                        workspace_id=self.project.account_id,purchase_id=second_purchase.pk,
                        target_id=self.target,
                    )
                # Exercise expiry after the actual funded queue insertion,
                # not an early source refusal. The whole debit/position must
                # roll back when the dedicated polling projection expires.
                with connection.cursor() as cursor:
                    cursor.execute(
                        """CREATE FUNCTION hookstride_data.fixture_delay_hold_retention()
                           RETURNS trigger LANGUAGE plpgsql AS $delay$
                           BEGIN
                             IF NEW.queue_kind='polling' THEN PERFORM pg_sleep(3); END IF;
                             RETURN NEW;
                           END;
                           $delay$"""
                    )
                    cursor.execute(
                        """CREATE TRIGGER fixture_delay_hold_retention BEFORE INSERT
                           ON hookstride_data.event_plan_funded_retention FOR EACH ROW
                           EXECUTE FUNCTION hookstride_data.fixture_delay_hold_retention()"""
                    )
                    cursor.execute(
                        """UPDATE hookstride_data.event_plan_polling_projection
                           SET expires_at=clock_timestamp()+interval '2 seconds'
                           WHERE project_id=%s""",(self.project.pk,),
                    )
                    cursor.execute(
                        "SELECT id FROM hookstride_data.event_plan_holds "
                        "WHERE inbound_receipt_id=%s",(original_receipt,),
                    )
                    first_hold=cursor.fetchone()[0]
                    cursor.execute(
                        "SELECT sum(consumed) FROM hookstride_data.event_plan_meter_lots "
                        "WHERE workspace_id=%s",(self.project.account_id,),
                    )
                    before_spent=cursor.fetchone()[0]
                with connect(worker_dsn,autocommit=True) as worker:
                    started=time.monotonic()
                    with self.assertRaises(Error) as late_polling:
                        worker.execute(
                            "SELECT hookstride_data.process_event_plan_hold(%s,%s,true)",
                            (self.project.pk,first_hold),
                        )
                    self.assertEqual(late_polling.exception.sqlstate,"HSB02")
                    self.assertGreaterEqual(time.monotonic()-started,3)
                with connection.cursor() as cursor:
                    cursor.execute(
                        "SELECT sum(consumed) FROM hookstride_data.event_plan_meter_lots "
                        "WHERE workspace_id=%s",(self.project.account_id,),
                    )
                    self.assertEqual(cursor.fetchone()[0],before_spent)
                    cursor.execute(
                        "SELECT count(*) FROM hookstride_data.event_plan_meter_receipts "
                        "WHERE kind='inbound'",
                    )
                    self.assertEqual(cursor.fetchone()[0],0)
                    for query in (
                        "SELECT count(*) FROM hookstride_data.delivery_outbox",
                        "SELECT count(*) FROM hookstride_data.polling_items",
                        "SELECT count(*) FROM hookstride_data.event_plan_funded_retention",
                    ):
                        cursor.execute(query)
                        self.assertEqual(cursor.fetchone()[0],0)
                    cursor.execute(
                        "SELECT state FROM hookstride_data.event_plan_holds WHERE id=%s",
                        (first_hold,),
                    )
                    self.assertEqual(cursor.fetchone(),("held",))
                    cursor.execute(
                        "DROP TRIGGER fixture_delay_hold_retention "
                        "ON hookstride_data.event_plan_funded_retention",
                    )
                    cursor.execute("DROP FUNCTION hookstride_data.fixture_delay_hold_retention()")
                    cursor.execute(
                        """UPDATE hookstride_data.event_plan_polling_projection
                           SET expires_at=clock_timestamp()+interval '90 seconds'
                           WHERE project_id=%s""",(self.project.pk,),
                    )
                sweep(released=2)
                invoke("hold-released")
                with connection.cursor() as cursor:
                    cursor.execute("SELECT id FROM hookstride_data.events WHERE status='pending'")
                    self.assertEqual({r[0] for r in cursor.fetchall()},held_events)
                    cursor.execute(
                        """SELECT count(*),sum(units) FROM hookstride_data.event_plan_meter_receipts
                           WHERE kind='inbound'""",
                    )
                    self.assertEqual(cursor.fetchone(),(2,3))
                    cursor.execute(
                        "SELECT active_items,active_bytes FROM hookstride_data.credit_hold_runtime",
                    )
                    self.assertEqual(cursor.fetchone(),(0,0))
                expired_receipt=str(self._fixture_expired_versioned_inbound_hold(source,endpoints))
                sweep(expired=1)
                invoke("hold-expired")
                with connection.cursor() as cursor:
                    cursor.execute(
                        """SELECT count(*),bool_and(e.payload='null'::jsonb)
                           FROM hookstride_data.events e JOIN hookstride_data.event_plan_holds h
                             ON h.id=e.versioned_hold_id WHERE h.inbound_receipt_id=%s""",
                        (expired_receipt,),
                    )
                    self.assertEqual(cursor.fetchone(),(2,True))
                    cursor.execute(
                        "SELECT count(*) FROM hookstride_data.event_plan_meter_receipts "
                        "WHERE receipt_id=%s",(expired_receipt,),
                    )
                    self.assertEqual(cursor.fetchone()[0],0)
                    cursor.execute(
                        "SELECT active_items,active_bytes FROM hookstride_data.credit_hold_runtime",
                    )
                    self.assertEqual(cursor.fetchone(),(0,0))
            if mode in ("polling","hold-inbound"):
                with connection.cursor() as cursor:
                    cursor.execute(
                        """SELECT i.position,m.units,o.event_id IS NULL
                           FROM hookstride_data.polling_items i
                           JOIN hookstride_data.event_plan_funded_retention f
                             ON f.event_id=i.event_id
                           JOIN hookstride_data.event_plan_meter_receipts m
                             ON m.receipt_id=f.meter_receipt_id
                           LEFT JOIN hookstride_data.delivery_outbox o ON o.event_id=i.event_id
                           WHERE i.project_id=%s AND i.destination_id=%s""",
                        (self.project.pk,endpoints[1].pk),
                    )
                    self.assertEqual(cursor.fetchall(),[(1,2,True)])
                    cursor.execute("SELECT count(*) FROM hookstride_data.event_plan_meter_receipts")
                    before=cursor.fetchone()[0]
                with connect(polling_dsn,autocommit=True) as poller:
                    query=(
                        "SELECT * FROM hookstride_data.poll_runtime_lease_batch"
                        "(%s,%s,%s,%s,10,4194304)"
                    )
                    with self.assertRaises(Error) as foreign_scope:
                        poller.execute(
                            query,(poll_key,self.project.pk,foreign_destination,polling_consumer),
                        )
                    self.assertEqual(foreign_scope.exception.sqlstate,"HSP03")
                    rows=poller.execute(
                        query,(poll_key,self.project.pk,endpoints[1].pk,polling_consumer),
                    ).fetchall()
                    self.assertEqual([row[0] for row in rows],[1])
                    row=rows[0]
                    self.assertEqual(poller.execute(
                        "SELECT hookstride_data.poll_runtime_lease_ack(%s,%s,%s,%s,%s,%s)",
                        (poll_key,self.project.pk,endpoints[1].pk,polling_consumer,row[5],row[0]),
                    ).fetchone()[0],1)
                with connection.cursor() as cursor:
                    cursor.execute("SELECT count(*) FROM hookstride_data.event_plan_meter_receipts")
                    self.assertEqual(cursor.fetchone()[0],before)
            if mode=="new":
                with connection.cursor() as cursor:
                    cursor.execute(
                        "SELECT id FROM hookstride_data.inbound_receipts "
                        "WHERE source_id=%s AND external_id='fanout-one'",(source.pk,),
                    )
                    original_receipt=str(cursor.fetchone()[0])
                self.assertEqual(self._reconcile_lot(lot_id),"consumed")
                invoke("sealed-duplicate")
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT count(*) FROM hookstride_data.inbound_receipts WHERE source_id=%s",
                    (foreign_source.pk,),
                )
                self.assertEqual(cursor.fetchone()[0],0)
        finally:
            with connection.cursor() as cursor:
                cursor.execute("DROP OWNED BY event_plan_inbound_fixture")
                cursor.execute("DROP ROLE event_plan_inbound_fixture")
                if mode in ("polling","hold-inbound"):
                    cursor.execute("DROP OWNED BY event_plan_polling_fixture")
                    cursor.execute("DROP ROLE event_plan_polling_fixture")
                if mode=="hold-inbound":
                    cursor.execute("DROP OWNED BY event_plan_hold_worker_fixture")
                    cursor.execute("DROP ROLE event_plan_hold_worker_fixture")

    def _fixture_expired_versioned_inbound_hold(self,source,endpoints):
        # Historical synthetic held notification, not a clock override or
        # production provider action. The actual worker sees real expiry.
        receipt,h_id=uuid4(),uuid4()
        body='{"id":"expired-hold","type":"fixture.fanout"}'
        fingerprint=hashlib.sha256(body.encode()).digest()
        accepted=timezone.now()-timedelta(hours=25)
        expires=accepted+timedelta(hours=24)
        with transaction.atomic(),connection.cursor() as cursor:
            cursor.execute(
                """INSERT INTO hookstride_data.inbound_receipts(
                   project_id,source_id,external_id,id,fingerprint,routed,accepted_at)
                   VALUES(%s,%s,'expired-hold',%s,%s,2,%s)""",
                (self.project.pk,source.pk,receipt,fingerprint,accepted),
            )
            cursor.execute(
                """INSERT INTO hookstride_data.event_plan_holds(
                   id,workspace_id,project_id,target_id,runtime_manifest_digest,hold_kind,
                   inbound_receipt_id,inbound_source_id,inbound_raw_bytes,inbound_routed,
                   inbound_event_type,receipt_scope,receipt_key,fingerprint,items,stored_bytes,
                   accepted_at,expires_at)
                   VALUES(%s,%s,%s,%s,%s,'inbound',%s,%s,%s,2,'fixture.fanout',
                          %s,'expired-hold',%s,2,8192,%s,%s)""",
                (h_id,self.project.account_id,self.project.pk,self.target,"b"*64,receipt,
                 source.pk,len(body.encode()),f"inbound:{source.pk}",fingerprint,accepted,expires),
            )
            cursor.execute(
                "INSERT INTO hookstride_data.event_plan_hold_schedule VALUES(%s,%s)",
                (h_id,accepted),
            )
            for endpoint in endpoints:
                event_id=uuid4()
                cursor.execute(
                    """INSERT INTO hookstride_data.events(
                       id,project_id,destination_id,event_type,payload,status,created_at,
                       idempotency_key,source_id,credit_hold_expires_at,versioned_hold_id)
                       VALUES(%s,%s,%s,'fixture.fanout',%s::jsonb,'held_for_credits',%s,
                              %s,%s,%s,%s)""",
                    (event_id,self.project.pk,endpoint.pk,body,accepted,
                     f"inbound:{receipt}",source.pk,expires,h_id),
                )
                cursor.execute(
                    """INSERT INTO hookstride_data.event_plan_hold_items(
                       hold_id,event_id,destination_id,queue_kind,raw_bytes,body_digest)
                       VALUES(%s,%s,%s,%s,%s,sha256(convert_to((%s::jsonb)::text,'UTF8')))""",
                    (h_id,event_id,endpoint.pk,endpoint.transport,len(body.encode()),body),
                )
            cursor.execute(
                """UPDATE hookstride_data.inbound_receipts SET versioned_hold_id=%s,
                   credit_hold_status='held_for_credits',credit_hold_expires_at=%s
                   WHERE id=%s AND source_id=%s""",(h_id,expires,receipt,source.pk),
            )
            cursor.execute(
                "UPDATE hookstride_data.credit_hold_runtime SET active_items=active_items+2, "
                "active_bytes=active_bytes+8192 WHERE singleton",
            )
        return receipt

    def test_restricted_custom_inbound_actual_https_once_per_notification(self):
        purchase=self.make_purchase()
        with patch("apps.billing.event_plan_runtime.activation_runtime_ready",return_value=True):
            purchase=activate_paid_event_plan(
                workspace_id=self.project.account_id,purchase_id=purchase.pk,target_id=self.target,
            )
        for index in range(6249):
            if index%500==0:
                with connection.cursor() as cursor:
                    cursor.execute(
                        """UPDATE hookstride_data.event_plan_meter_lots
                           SET authority_until=clock_timestamp()+interval '90 seconds'
                           WHERE purchase_id=%s""",(purchase.pk,),
                    )
            self.assertEqual(self.debit(),("payload-64kib-v1",4,False))
        self.assertEqual(self.debit(size=1),("payload-64kib-v1",1,False))
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT lot_id FROM hookstride_data.event_plan_meter_lots WHERE purchase_id=%s",
                (purchase.pk,),
            )
            lot_id=cursor.fetchone()[0]
        self._run_restricted_inbound("new",lot_id)
        self.assertEqual(self.consumed(lot_id),25000)
        with connection.cursor() as cursor:
            cursor.execute(
                """SELECT count(*),sum(m.units) FROM hookstride_data.event_plan_meter_receipts m
                   JOIN hookstride_data.inbound_receipts r ON r.id=m.receipt_id
                    AND r.project_id=m.project_id WHERE m.kind='inbound'"""
            )
            self.assertEqual(cursor.fetchone(),(2,3))
            cursor.execute(
                """SELECT m.payload_bytes,m.units,r.routed
                   FROM hookstride_data.event_plan_meter_receipts m
                   JOIN hookstride_data.inbound_receipts r ON r.id=m.receipt_id
                   WHERE r.external_id='fanout-one'"""
            )
            self.assertEqual(cursor.fetchone(),(65537,2,2))
            cursor.execute(
                """SELECT f.retention_days,count(*),count(DISTINCT f.meter_receipt_id)
                   FROM hookstride_data.event_plan_funded_retention f GROUP BY f.retention_days""",
            )
            self.assertEqual(cursor.fetchall(),[(30,2,1)])
            self.assertTrue(EventPlanLotReconciliation.objects.filter(pk=lot_id).exists())
            cursor.execute("SELECT count(*) FROM hookstride_data.events")
            self.assertEqual(cursor.fetchone()[0],2)
            cursor.execute("SELECT count(*) FROM hookstride_data.delivery_outbox")
            self.assertEqual(cursor.fetchone()[0],2)
            cursor.execute("SELECT count(*) FROM hookstride_data.monthly_usage")
            self.assertEqual(cursor.fetchone()[0],0)
            cursor.execute("SELECT count(*) FROM hookstride_data.inbound_receipts")
            self.assertEqual(cursor.fetchone()[0],2)
            cursor.execute(
                "SELECT count(*) FROM hookstride_data.versioned_inbound_acceptance_witness",
            )
            self.assertEqual(cursor.fetchone()[0],0)

    def test_restricted_inbound_mixed_http_polling_funds_one_notification(self):
        purchase=self.make_purchase()
        with patch("apps.billing.event_plan_runtime.activation_runtime_ready",return_value=True):
            purchase=activate_paid_event_plan(
                workspace_id=self.project.account_id,purchase_id=purchase.pk,target_id=self.target,
            )
        for index in range(6249):
            if index%500==0:
                with connection.cursor() as cursor:
                    cursor.execute(
                        """UPDATE hookstride_data.event_plan_meter_lots
                           SET authority_until=clock_timestamp()+interval '90 seconds'
                           WHERE purchase_id=%s""",(purchase.pk,),
                    )
            self.assertEqual(self.debit(),("payload-64kib-v1",4,False))
        self.assertEqual(self.debit(size=1),("payload-64kib-v1",1,False))
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT lot_id FROM hookstride_data.event_plan_meter_lots WHERE purchase_id=%s",
                (purchase.pk,),
            )
            lot_id=cursor.fetchone()[0]
        self._run_restricted_inbound("polling",lot_id)
        self.assertEqual(self.consumed(lot_id),25000)
        with connection.cursor() as cursor:
            cursor.execute(
                """SELECT f.queue_kind,f.retention_days,m.units
                   FROM hookstride_data.event_plan_funded_retention f
                   JOIN hookstride_data.event_plan_meter_receipts m
                     ON m.receipt_id=f.meter_receipt_id
                   ORDER BY f.queue_kind""",
            )
            self.assertEqual(cursor.fetchall(),[("http",30,2),("polling",30,2)])
            cursor.execute(
                """SELECT count(*),sum(units) FROM hookstride_data.event_plan_meter_receipts
                   WHERE kind='inbound'""",
            )
            self.assertEqual(cursor.fetchone(),(2,3))
            cursor.execute("SELECT count(*) FROM hookstride_data.delivery_outbox")
            self.assertEqual(cursor.fetchone()[0],1)

    def test_restricted_inbound_held_fanout_and_zero_release_expiry(self):
        purchase=self.make_purchase()
        with patch("apps.billing.event_plan_runtime.activation_runtime_ready",return_value=True):
            purchase=activate_paid_event_plan(
                workspace_id=self.project.account_id,purchase_id=purchase.pk,target_id=self.target,
            )
        for index in range(6249):
            if index%500==0:
                with connection.cursor() as cursor:
                    cursor.execute(
                        """UPDATE hookstride_data.event_plan_meter_lots
                           SET authority_until=clock_timestamp()+interval '90 seconds'
                           WHERE purchase_id=%s""",(purchase.pk,),
                    )
            self.assertEqual(self.debit(),("payload-64kib-v1",4,False))
        self.assertEqual(self.debit(size=131073),("payload-64kib-v1",3,False))
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT lot_id FROM hookstride_data.event_plan_meter_lots WHERE purchase_id=%s",
                (purchase.pk,),
            )
            lot_id=cursor.fetchone()[0]
        self._run_restricted_inbound("hold-inbound",lot_id)
        self.assertEqual(self.consumed(lot_id),25000)
        with connection.cursor() as cursor:
            cursor.execute(
                """SELECT f.queue_kind,f.retention_days,m.units
                   FROM hookstride_data.event_plan_funded_retention f
                   JOIN hookstride_data.event_plan_meter_receipts m
                     ON m.receipt_id=f.meter_receipt_id ORDER BY f.queue_kind""",
            )
            self.assertEqual(cursor.fetchall(),[("http",30,2),("polling",30,2)])
            cursor.execute("SELECT count(*) FROM hookstride_data.delivery_outbox")
            self.assertEqual(cursor.fetchone()[0],1)

    def test_restricted_custom_inbound_actual_https_grandfathered_event_credit(self):
        subscription,old=self.legacy_balance()
        purchase=self.make_purchase()
        new_lot,legacy_lot,_=self.handoff(purchase,subscription,old)
        self._run_restricted_inbound("legacy",new_lot)
        self.assertEqual(self.consumed(legacy_lot),1)
        self.assertEqual(self.consumed(new_lot),0)
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT payload_bytes,units,policy FROM hookstride_data.event_plan_meter_receipts"
            )
            self.assertEqual(cursor.fetchone(),(65537,1,"event-v1"))
            cursor.execute("SELECT accepted FROM hookstride_data.monthly_usage")
            self.assertEqual(cursor.fetchone()[0],3)
            cursor.execute("SELECT count(*) FROM hookstride_data.inbound_receipts")
            self.assertEqual(cursor.fetchone()[0],1)
            cursor.execute("SELECT count(*) FROM hookstride_data.events")
            self.assertEqual(cursor.fetchone()[0],2)
            cursor.execute("SELECT count(*) FROM hookstride_data.delivery_outbox")
            self.assertEqual(cursor.fetchone()[0],2)

    def test_restricted_inbound_late_source_authority_expiry_rolls_back(self):
        first=self.make_purchase()
        with transaction.atomic():
            self.stamp_fixture_activation(first)
            first_lot=self.publish_fixture_lot(first)
        second=self.make_purchase(units=100_000)
        with transaction.atomic():
            self.stamp_fixture_activation(second)
            projected_lot=self.publish_fixture_lot(second)
        self._run_restricted_inbound("expiry",projected_lot)
        self.assertEqual(self.consumed(first_lot),0)
        self.assertEqual(self.consumed(projected_lot),0)
        with connection.cursor() as cursor:
            for query in (
                "SELECT count(*) FROM hookstride_data.inbound_receipts",
                "SELECT count(*) FROM hookstride_data.events",
                "SELECT count(*) FROM hookstride_data.delivery_outbox",
                "SELECT count(*) FROM hookstride_data.event_plan_meter_receipts",
                "SELECT count(*) FROM hookstride_data.versioned_inbound_acceptance_witness",
                "SELECT count(*) FROM hookstride_data.event_plan_funded_retention",
            ):
                cursor.execute(query)
                self.assertEqual(cursor.fetchone()[0],0)

    def _run_restricted_outbound(self, mode):
        # Exact synthetic source/target only. The Go test uses a separate
        # actual restricted login, no owner credentials or production DSN.
        runner=os.environ.get("HOOKSTRIDE_VERSIONED_OUTBOUND_TEST_BINARY")
        self.assertTrue(runner and Path(runner).is_file())
        first,second,foreign,foreign_project=uuid4(),uuid4(),uuid4(),uuid4()
        foreign_event=None
        foreign_workspace=None
        polling_consumer=None
        if mode in ("polling","hold-polling"):
            self.project.refresh_from_db()
            source_fence=self.project.django_admission_epoch or uuid4()
            Project.objects.filter(pk=self.project.pk,django_admission_epoch__isnull=True).update(
                django_admission_epoch=source_fence,
            )
            first=Endpoint.objects.create(
                project=self.project,name="Versioned HTTP",
                url="https://example.invalid/polling-fixture",
            ).pk
            second=Endpoint.objects.create(
                project=self.project,name="Versioned polling",transport="polling",url="",
                auto_replay_epoch=None,auto_replay_preference=False,
            ).pk
            polling_consumer=uuid4()
        if mode in ("hold","retention-team","retention-free"):
            first,second=(Endpoint.objects.create(
                project=self.project,name=f"Held fixture {index}",
                url=f"https://example.invalid/hold/{index}",
            ).pk for index in range(2))
        if mode=="replay":
            foreign_owner=verified_user(
                email=f"versioned-foreign-{uuid4()}@example.invalid",
                workspace_name="Foreign versioned fixture",
            )
            other=create_test_project(foreign_owner)
            foreign_project,foreign_workspace=other.pk,other.account_id
            self.assertNotEqual(foreign_workspace,self.project.account_id)
            foreign_event=uuid4()
        with connection.cursor() as cursor:
            cursor.execute((ROOT/"dataplane/versioned_outbound_acceptance_witness.sql").read_text())
            for filename in (
                "polling_control_authority.sql","polling_runtime_authority.sql",
                "polling_role_readiness.sql","polling_lease_schema.sql","polling_leases.sql",
                "polling_projection.sql","event_plan_polling.sql",
            ):
                cursor.execute((ROOT/"dataplane"/filename).read_text())
            cursor.execute((ROOT/"dataplane/event_plan_holds.sql").read_text())
            cursor.execute((ROOT/"dataplane/event_plan_outbound_acceptance.sql").read_text())
            cursor.execute((ROOT/"dataplane/event_plan_funded_retention.sql").read_text())
            cursor.execute((ROOT/"dataplane/event_plan_delivery_prune.sql").read_text())
            cursor.execute(
                "INSERT INTO hookstride_data.projects(id,config_expires_at) "
                "VALUES(%s,clock_timestamp()+interval '2 hours')",(foreign_project,),
            )
            if mode in ("polling","hold-polling"):
                # Only disposable test schema drops the old HTTP-only fence.
                # Destination transport itself remains immutable.
                cursor.execute(
                    "ALTER TABLE hookstride_data.destinations "
                    "DROP CONSTRAINT go_destination_http_transport_only",
                )
            for project,destination in (
                (self.project.pk,first),(self.project.pk,second),(foreign_project,foreign),
            ):
                cursor.execute(
                    "INSERT INTO hookstride_data.destinations(project_id,id,transport) "
                    "VALUES(%s,%s,%s)",
                    (project,destination,
                     "polling" if mode in ("polling","hold-polling")
                     and destination==second else "http"),
                )
            if mode in ("polling","hold-polling"):
                cursor.execute(
                    """INSERT INTO hookstride_data.polling_streams
                       (project_id,destination_id,consumer_group_limit) VALUES(%s,%s,3)""",
                    (self.project.pk,second),
                )
                cursor.execute(
                    """INSERT INTO hookstride_data.polling_consumers
                       (project_id,destination_id,id,name) VALUES(%s,%s,%s,'isolated poller')""",
                    (self.project.pk,second,polling_consumer),
                )
                cursor.execute(
                    """INSERT INTO hookstride_data.polling_credentials
                       (digest,project_id,destination_id,consumer_id,can_read,can_ack,expires_at)
                       VALUES(%s,%s,%s,%s,true,true,clock_timestamp()+interval '1 hour')""",
                    (hashlib.sha256(b"synthetic-versioned-poller").digest(),
                     self.project.pk,second,polling_consumer),
                )
                cursor.execute(
                    "CREATE ROLE event_plan_polling_fixture LOGIN NOINHERIT "
                    "PASSWORD 'synthetic-event-plan-polling'",
                )
                cursor.execute(
                    "GRANT USAGE ON SCHEMA hookstride_data TO event_plan_polling_fixture",
                )
                for grant in (
                    "GRANT EXECUTE ON FUNCTION hookstride_data.polling_lease_runtime_ready(uuid) "
                    "TO event_plan_polling_fixture",
                    "GRANT EXECUTE ON FUNCTION hookstride_data.poll_runtime_lease_batch"
                    "(bytea,uuid,uuid,uuid,integer,integer) TO event_plan_polling_fixture",
                    "GRANT EXECUTE ON FUNCTION hookstride_data.poll_runtime_lease_ack"
                    "(bytea,uuid,uuid,uuid,uuid,bigint) TO event_plan_polling_fixture",
                ):
                    cursor.execute(grant)
                cursor.execute("CREATE SCHEMA poller_role_drift_fixture")
                try:
                    cursor.execute("CREATE TABLE poller_role_drift_fixture.data(value integer)")
                    cursor.execute(
                        "GRANT SELECT (value) ON poller_role_drift_fixture.data "
                        "TO event_plan_polling_fixture",
                    )
                    cursor.execute(
                        "SELECT hookstride_data.event_plan_polling_login_exact("
                        "'event_plan_polling_fixture'::regrole::oid)",
                    )
                    self.assertEqual(cursor.fetchone(),(False,))
                finally:
                    cursor.execute("DROP SCHEMA poller_role_drift_fixture CASCADE")
                cursor.execute(
                    "SELECT hookstride_data.event_plan_polling_login_exact("
                    "'event_plan_polling_fixture'::regrole::oid)",
                )
                self.assertEqual(cursor.fetchone(),(True,))
            if foreign_event:
                cursor.execute(
                    "INSERT INTO hookstride_data.workspace_intake_projects "
                    "(project_id,workspace_id) "
                    "VALUES(%s,%s)",(foreign_project,foreign_workspace),
                )
                cursor.execute(
                    """INSERT INTO hookstride_data.events
                       (id,project_id,destination_id,event_type,payload,status)
                       VALUES(%s,%s,%s,'fixture.foreign','{"tenant":"foreign-fixture"}'::jsonb,
                              'delivered')""",
                    (foreign_event,foreign_project,foreign),
                )
            for name,scope,revoked in (
                ("write",["events:write"],False),("read",["events:read"],False),
                ("revoked",["events:write"],True),("replay",["events:replay"],False),
                ("replay_read",["events:read","events:replay"],False),
            ):
                key=hashlib.sha256(f"whrk_synthetic_event_plan_{name}".encode()).digest()
                cursor.execute(
                    """INSERT INTO hookstride_data.api_keys(digest,project_id,scopes,revoked_at)
                       VALUES(%s,%s,%s::text[],CASE WHEN %s THEN clock_timestamp() END)""",
                    (key,self.project.pk,scope,revoked),
                )
            cursor.execute(
                "CREATE ROLE event_plan_outbound_fixture LOGIN NOINHERIT "
                "PASSWORD 'synthetic-event-plan-outbound'",
            )
        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    "GRANT USAGE ON SCHEMA hookstride_data TO event_plan_outbound_fixture",
                )
                cursor.execute(
                    "GRANT EXECUTE ON FUNCTION hookstride_data.event_plan_accept_outbound"
                    "(bytea,text,text,text,jsonb,uuid,boolean) TO event_plan_outbound_fixture",
                )
                cursor.execute(
                    """INSERT INTO hookstride_data.event_plan_outbound_runtime
                       (singleton,login_oid,target_id,runtime_manifest_digest,authority_until)
                       VALUES(true,'event_plan_outbound_fixture'::regrole::oid,%s,%s,
                              clock_timestamp()+interval '100 seconds')""",
                    (self.target,"b"*64),
                )
                cursor.execute(
                    """UPDATE hookstride_data.event_plan_meter_lots
                       SET authority_until=clock_timestamp()+interval '100 seconds'
                       WHERE workspace_id=%s AND sealed_at IS NULL""",(self.project.account_id,),
                )
            cfg=connection.settings_dict
            self.assertEqual(cfg["NAME"],"test_hookstride_ci")
            dsn=make_conninfo(
                host=cfg["HOST"],port=cfg["PORT"],dbname=cfg["NAME"],
                user="event_plan_outbound_fixture",password="synthetic-event-plan-outbound",
                sslmode="disable",
            )
            replay_source=""

            def invoke(test_mode):
                result=subprocess.run(
                    [runner,"-test.run","^TestVersionedOutboundRestrictedHTTPS$","-test.v"],
                    timeout=50,check=False,capture_output=True,text=True,
                    env={
                        "PATH":os.defpath,"RUNNER_ENVIRONMENT":"github-hosted",
                        "HOOKSTRIDE_VERSIONED_OUTBOUND_TEST_DSN":dsn,
                        "HOOKSTRIDE_VERSIONED_OUTBOUND_FIRST":str(first),
                        "HOOKSTRIDE_VERSIONED_OUTBOUND_SECOND":str(second),
                        "HOOKSTRIDE_VERSIONED_OUTBOUND_FOREIGN":str(foreign),
                        "HOOKSTRIDE_VERSIONED_OUTBOUND_MODE":test_mode,
                        "HOOKSTRIDE_VERSIONED_REPLAY_SOURCE":str(replay_source),
                        "HOOKSTRIDE_VERSIONED_REPLAY_FOREIGN_EVENT":str(foreign_event or ""),
                    },
                )
                self.assertEqual(result.returncode,0,result.stdout[-4000:])
                self.assertIn("--- PASS: TestVersionedOutboundRestrictedHTTPS",result.stdout)

            if mode=="new":
                for target,manifest,fresh in (
                    (uuid4(),"b"*64,True),(self.target,"c"*64,True),
                    (self.target,"b"*64,False),
                ):
                    with connection.cursor() as cursor:
                        cursor.execute(
                            """UPDATE hookstride_data.event_plan_outbound_runtime
                               SET target_id=%s,runtime_manifest_digest=%s,
                                   authority_until=clock_timestamp()+CASE WHEN %s
                                       THEN interval '100 seconds' ELSE interval '-1 second' END""",
                            (target,manifest,fresh),
                        )
                    invoke("drift")
                with connection.cursor() as cursor:
                    cursor.execute(
                        """UPDATE hookstride_data.event_plan_outbound_runtime
                           SET target_id=%s,runtime_manifest_digest=%s,
                               authority_until=clock_timestamp()+interval '100 seconds'""",
                        (self.target,"b"*64),
                    )
                drifts=(
                    (
                        "GRANT SELECT ON hookstride_data.event_plan_meter_lots "
                        "TO event_plan_outbound_fixture",
                        "REVOKE SELECT ON hookstride_data.event_plan_meter_lots "
                        "FROM event_plan_outbound_fixture",
                    ),
                    (
                        "GRANT EXECUTE ON FUNCTION "
                        "hookstride_data.event_plan_meter_conflicting_grant(uuid) "
                        "TO event_plan_outbound_fixture",
                        "REVOKE EXECUTE ON FUNCTION "
                        "hookstride_data.event_plan_meter_conflicting_grant(uuid) "
                        "FROM event_plan_outbound_fixture",
                    ),
                    (
                        "GRANT CREATE ON SCHEMA hookstride_data TO event_plan_outbound_fixture",
                        "REVOKE CREATE ON SCHEMA hookstride_data FROM event_plan_outbound_fixture",
                    ),
                    (
                        "GRANT USAGE ON SCHEMA hookstride_data TO event_plan_outbound_fixture "
                        "WITH GRANT OPTION",
                        "REVOKE GRANT OPTION FOR USAGE ON SCHEMA hookstride_data "
                        "FROM event_plan_outbound_fixture",
                    ),
                    (
                        "GRANT EXECUTE ON FUNCTION hookstride_data.event_plan_accept_outbound"
                        "(bytea,text,text,text,jsonb,uuid,boolean) TO event_plan_outbound_fixture "
                        "WITH GRANT OPTION",
                        "REVOKE GRANT OPTION FOR EXECUTE ON FUNCTION "
                        "hookstride_data.event_plan_accept_outbound"
                        "(bytea,text,text,text,jsonb,uuid,boolean) "
                        "FROM event_plan_outbound_fixture",
                    ),
                    (
                        "GRANT CONNECT ON DATABASE test_hookstride_ci "
                        "TO event_plan_outbound_fixture WITH GRANT OPTION",
                        "REVOKE GRANT OPTION FOR CONNECT ON DATABASE test_hookstride_ci "
                        "FROM event_plan_outbound_fixture",
                    ),
                    (
                        "GRANT TEMP ON DATABASE test_hookstride_ci "
                        "TO event_plan_outbound_fixture WITH GRANT OPTION",
                        "REVOKE GRANT OPTION FOR TEMP ON DATABASE test_hookstride_ci "
                        "FROM event_plan_outbound_fixture",
                    ),
                )
                for grant,revoke in drifts:
                    with connection.cursor() as cursor:
                        cursor.execute(grant)
                    try:
                        invoke("drift")
                    finally:
                        with connection.cursor() as cursor:
                            cursor.execute(revoke)
                with connection.cursor() as cursor:
                    cursor.execute("CREATE ROLE event_plan_outbound_extra NOLOGIN")
                try:
                    for grant,revoke in (
                        (
                            "GRANT event_plan_outbound_extra TO event_plan_outbound_fixture",
                            "REVOKE event_plan_outbound_extra FROM event_plan_outbound_fixture",
                        ),
                        (
                            "GRANT event_plan_outbound_fixture TO event_plan_outbound_extra",
                            "REVOKE event_plan_outbound_fixture FROM event_plan_outbound_extra",
                        ),
                    ):
                        with connection.cursor() as cursor:
                            cursor.execute(grant)
                        try:
                            invoke("drift")
                        finally:
                            with connection.cursor() as cursor:
                                cursor.execute(revoke)
                finally:
                    with connection.cursor() as cursor:
                        cursor.execute("DROP ROLE event_plan_outbound_extra")
                with connection.cursor() as cursor:
                    cursor.execute("ALTER ROLE event_plan_outbound_fixture INHERIT")
                try:
                    invoke("drift")
                finally:
                    with connection.cursor() as cursor:
                        cursor.execute("ALTER ROLE event_plan_outbound_fixture NOINHERIT")
            if mode=="replay":
                invoke("replay-seed")
                with connection.cursor() as cursor:
                    cursor.execute(
                        "UPDATE hookstride_data.events SET status='delivered' "
                        "WHERE project_id=%s AND idempotency_key='replay-source' RETURNING id",
                        (self.project.pk,),
                    )
                    replay_source=cursor.fetchone()[0]
                    cursor.execute(
                        "DELETE FROM hookstride_data.delivery_outbox WHERE event_id=%s",
                        (replay_source,),
                    )
            if mode in ("polling","hold-polling"):
                polling_dsn=make_conninfo(
                    host=cfg["HOST"],port=cfg["PORT"],dbname=cfg["NAME"],
                    user="event_plan_polling_fixture",password="synthetic-event-plan-polling",
                    sslmode="disable",
                )
                poll_key=hashlib.sha256(b"synthetic-versioned-poller").digest()
                with connect(polling_dsn,autocommit=True) as poller:
                    self.assertEqual(poller.execute(
                        "SELECT hookstride_data.polling_lease_runtime_ready(%s)",(self.target,),
                    ).fetchone(),(True,))
                with connection.cursor() as cursor:
                    generation,admission,lease=1,uuid4(),uuid4()
                    cursor.execute(
                        """UPDATE hookstride_data.projects SET config_generation=%s,
                           polling_admission_epoch=%s,polling_lease_epoch=%s WHERE id=%s""",
                        (generation,admission,lease,self.project.pk),
                    )
                    cursor.execute(
                        """INSERT INTO hookstride_data.event_plan_polling_projection
                           (project_id,workspace_id,target_id,lot_id,runtime_manifest_digest,
                            config_generation,source_fence_epoch,admission_epoch,lease_epoch,
                            runtime_login_oid,
                            group_limit,expires_at)
                           SELECT %s,%s,%s,l.lot_id,%s,%s,%s,%s,%s,
                                  'event_plan_polling_fixture'::regrole::oid,
                                  3,clock_timestamp()+interval '90 seconds'
                           FROM hookstride_data.event_plan_meter_lots l WHERE l.workspace_id=%s
                             AND l.policy='payload-64kib-v1' AND l.sealed_at IS NULL""",
                        (self.project.pk,self.project.account_id,self.target,"b"*64,
                         generation,source_fence,admission,lease,self.project.account_id),
                    )
            if mode in ("hold","hold-polling"):
                with connection.cursor() as cursor:
                    cursor.execute(
                        "CREATE ROLE event_plan_hold_worker_fixture LOGIN NOINHERIT "
                        "PASSWORD 'synthetic-event-plan-hold-worker'",
                    )
                    cursor.execute(
                        "GRANT USAGE ON SCHEMA hookstride_data TO event_plan_hold_worker_fixture",
                    )
                    for grant in (
                        "GRANT EXECUTE ON FUNCTION hookstride_data.process_event_plan_hold"
                        "(uuid,uuid,boolean) TO event_plan_hold_worker_fixture",
                        "GRANT EXECUTE ON FUNCTION hookstride_data.event_plan_hold_heartbeat"
                        "(uuid,text) TO event_plan_hold_worker_fixture",
                        "GRANT EXECUTE ON FUNCTION hookstride_data.event_plan_due_holds"
                        "(uuid,text,integer,boolean) TO event_plan_hold_worker_fixture",
                        "GRANT EXECUTE ON FUNCTION hookstride_data.event_plan_defer_hold"
                        "(uuid,uuid) TO event_plan_hold_worker_fixture",
                    ):
                        cursor.execute(grant)
                    cursor.execute(
                        """INSERT INTO hookstride_data.event_plan_hold_runtime
                           VALUES(true,%s,'event_plan_hold_worker_fixture'::regrole::oid,%s,
                                  clock_timestamp()-interval '1 second',
                                  clock_timestamp()+interval '10 minutes')""",
                        (self.target,"b"*64),
                    )
                    cursor.execute(
                        "UPDATE hookstride_data.credit_hold_runtime "
                        "SET workspace_items=%s WHERE singleton",
                        (2 if mode=="hold-polling" else 1,),
                    )
            if mode in ("hold","hold-polling"):
                worker_dsn=make_conninfo(
                    host=cfg["HOST"],port=cfg["PORT"],dbname=cfg["NAME"],
                    user="event_plan_hold_worker_fixture",
                    password="synthetic-event-plan-hold-worker",
                    sslmode="disable",
                )

                def sweep(released=0,expired=0,deferred=0):
                    result=subprocess.run(
                        [runner,"-test.run","^TestVersionedHoldWorkerRestrictedSweep$","-test.v"],
                        timeout=30,check=False,capture_output=True,text=True,
                        env={
                            "PATH":os.defpath,"RUNNER_ENVIRONMENT":"github-hosted",
                            "HOOKSTRIDE_VERSIONED_HOLD_WORKER_TEST_DSN":worker_dsn,
                            "HOOKSTRIDE_VERSIONED_HOLD_TARGET":str(self.target),
                            "HOOKSTRIDE_VERSIONED_HOLD_RELEASED":str(released),
                            "HOOKSTRIDE_VERSIONED_HOLD_EXPIRED":str(expired),
                            "HOOKSTRIDE_VERSIONED_HOLD_DEFERRED":str(deferred),
                        },
                    )
                    self.assertEqual(result.returncode,0,result.stdout[-4000:])
                    self.assertIn("--- PASS: TestVersionedHoldWorkerRestrictedSweep",result.stdout)

                def process(hold_id,project=None):
                    with connect(worker_dsn,autocommit=True) as worker:
                        return worker.execute(
                            "SELECT hookstride_data.process_event_plan_hold(%s,%s,true)",
                            (project or self.project.pk,hold_id),
                        ).fetchone()[0]

                # Real restricted worker starts its own short heartbeat. No
                # owner-written fake readiness.
                sweep()
            invoke(mode)
            if mode=="retention-team":
                self._assert_commissioned_retention(cfg,first)
            if mode=="polling":
                # Fully exhaust all remaining credit before reading a funded
                # stream. Fetch/ack must not spend or require another unit.
                self.assertEqual(self.debit(size=131073),("payload-64kib-v1",3,False))
                with connection.cursor() as cursor:
                    cursor.execute(
                        """SELECT i.position,m.units,o.event_id IS NULL,
                                  i.versioned_acceptance_xid=m.versioned_acceptance_xid
                           FROM hookstride_data.polling_items i
                           JOIN hookstride_data.event_plan_meter_receipts m
                             ON m.receipt_id=i.event_id
                           LEFT JOIN hookstride_data.delivery_outbox o ON o.event_id=i.event_id
                           WHERE i.project_id=%s AND i.destination_id=%s ORDER BY i.position""",
                        (self.project.pk,second),
                    )
                    self.assertEqual(cursor.fetchall(),[(1,2,True,True),(2,1,True,True)])
                    cursor.execute(
                        "SELECT count(*),min(retention_days),max(retention_days) "
                        "FROM hookstride_data.event_plan_funded_retention "
                        "WHERE queue_kind='polling'",
                    )
                    self.assertEqual(cursor.fetchone(),(2,30,30))
                    cursor.execute("SELECT count(*) FROM hookstride_data.delivery_outbox")
                    self.assertEqual(cursor.fetchone()[0],1)
                    cursor.execute("SELECT count(*) FROM hookstride_data.event_plan_meter_receipts")
                    receipt_count=cursor.fetchone()[0]
                with connect(polling_dsn,autocommit=True) as poller:
                    query=(
                        "SELECT * FROM hookstride_data.poll_runtime_lease_batch"
                        "(%s,%s,%s,%s,10,4194304)"
                    )
                    with self.assertRaises(Error) as foreign_scope:
                        poller.execute(query,(poll_key,self.project.pk,foreign,polling_consumer))
                    self.assertEqual(foreign_scope.exception.sqlstate,"HSP03")
                    with self.assertRaises(Error) as direct:
                        poller.execute("SELECT count(*) FROM hookstride_data.polling_items")
                    self.assertEqual(direct.exception.sqlstate,"42501")
                    rows=poller.execute(
                        query,(poll_key,self.project.pk,second,polling_consumer),
                    ).fetchall()
                    self.assertEqual([row[0] for row in rows],[1,2])
                    for row in rows:
                        result=poller.execute(
                            "SELECT hookstride_data.poll_runtime_lease_ack(%s,%s,%s,%s,%s,%s)",
                            (poll_key,self.project.pk,second,polling_consumer,row[5],row[0]),
                        ).fetchone()[0]
                        self.assertEqual(result,row[0])
                with connection.cursor() as cursor:
                    cursor.execute("SELECT count(*) FROM hookstride_data.event_plan_meter_receipts")
                    self.assertEqual(cursor.fetchone()[0],receipt_count)
                    cursor.execute(
                        "DELETE FROM hookstride_data.event_plan_polling_projection "
                        "WHERE project_id=%s",
                        (self.project.pk,),
                    )
                invoke("polling-stale")
                with connect(polling_dsn,autocommit=True) as poller:
                    with self.assertRaises(Error) as no_fallback:
                        poller.execute(query,(poll_key,self.project.pk,second,polling_consumer))
                    self.assertEqual(no_fallback.exception.sqlstate,"HSB02")
            if mode=="hold":
                with connection.cursor() as cursor:
                    cursor.execute(
                        """SELECT h.id,i.event_id,i.raw_bytes,h.expires_at-h.accepted_at,
                                  h.state,e.status
                           FROM hookstride_data.event_plan_holds h
                           JOIN hookstride_data.event_plan_hold_items i ON i.hold_id=h.id
                           JOIN hookstride_data.events e ON e.id=i.event_id
                           WHERE h.receipt_key='held-stable'"""
                    )
                    hold_id,event_id,raw,deadline,state,status=cursor.fetchone()
                    self.assertEqual((raw,deadline,state,status),
                                     (65537,timedelta(days=1),"held","held_for_credits"))
                    cursor.execute(
                        "SELECT count(*) FROM hookstride_data.delivery_outbox WHERE event_id=%s",
                        (event_id,),
                    )
                    self.assertEqual(cursor.fetchone()[0],0)
                    cursor.execute(
                        "SELECT count(*) FROM hookstride_data.event_plan_meter_receipts "
                        "WHERE receipt_id=%s",
                        (event_id,),
                    )
                    self.assertEqual(cursor.fetchone()[0],0)
                    cursor.execute(
                        "SELECT active_items FROM hookstride_data.credit_hold_runtime "
                        "WHERE singleton",
                    )
                    self.assertEqual(cursor.fetchone()[0],1)
                    cursor.execute(
                        "SELECT count(*) FROM hookstride_data.acceptance_receipts "
                        "WHERE idempotency_key IN("
                        "'held-buffer-full','no-hold-opt-in','no-hold-priority')",
                    )
                    self.assertEqual(cursor.fetchone()[0],0)
                with connect(worker_dsn,autocommit=True) as worker:
                    for query in (
                        "SELECT count(*) FROM hookstride_data.event_plan_holds",
                        "SELECT hookstride_data.event_plan_finalize_hold(NULL,true)",
                    ):
                        with self.assertRaises(Error) as direct:
                            worker.execute(query)
                        self.assertEqual(direct.exception.sqlstate,"42501")
                with self.assertRaises(Error) as wrong_scope:
                    process(hold_id,uuid4())
                self.assertEqual(wrong_scope.exception.sqlstate,"HS404")
                with self.assertRaises(Error) as unfunded:
                    process(hold_id)
                self.assertEqual(unfunded.exception.sqlstate,"HS429")
                sweep(deferred=1)
                with connection.cursor() as cursor:
                    cursor.execute(
                        "SELECT next_check_at>clock_timestamp() "
                        "FROM hookstride_data.event_plan_hold_schedule WHERE hold_id=%s",(hold_id,),
                    )
                    self.assertEqual(cursor.fetchone(),(True,))
                second_purchase=self.make_purchase(units=100_000)
                with patch(
                    "apps.billing.event_plan_runtime.activation_runtime_ready",return_value=True,
                ):
                    activate_paid_event_plan(
                        workspace_id=self.project.account_id,purchase_id=second_purchase.pk,
                        target_id=self.target,
                    )
                with connection.cursor() as cursor:
                    cursor.execute(
                        "SELECT next_check_at<=clock_timestamp() "
                        "FROM hookstride_data.event_plan_hold_schedule WHERE hold_id=%s",
                        (hold_id,),
                    )
                    self.assertEqual(cursor.fetchone(),(True,))
                sweep(released=1)
                self.assertEqual(process(hold_id),"released")
                with connection.cursor() as cursor:
                    cursor.execute(
                        """SELECT e.status,m.units,m.payload_bytes,
                                  o.event_id=e.id,
                                  o.versioned_acceptance_xid=m.versioned_acceptance_xid
                           FROM hookstride_data.events e
                           JOIN hookstride_data.event_plan_meter_receipts m ON m.receipt_id=e.id
                           JOIN hookstride_data.delivery_outbox o ON o.event_id=e.id
                           WHERE e.id=%s""",
                        (event_id,),
                    )
                    self.assertEqual(cursor.fetchone(),("pending",2,65537,True,True))
                    cursor.execute(
                        """SELECT f.retention_days,f.funded_at>=e.created_at
                           FROM hookstride_data.event_plan_funded_retention f
                           JOIN hookstride_data.events e ON e.id=f.event_id WHERE f.event_id=%s""",
                        (event_id,),
                    )
                    self.assertEqual(cursor.fetchone(),(30,True))
                    cursor.execute(
                        "SELECT active_items,active_bytes FROM hookstride_data.credit_hold_runtime "
                        "WHERE singleton",
                    )
                    self.assertEqual(cursor.fetchone(),(0,0))
                invoke("hold-released")
                self._assert_expired_versioned_hold(first,process,sweep)
            if mode=="hold-polling":
                with connection.cursor() as cursor:
                    cursor.execute(
                        """SELECT h.id,i.event_id,i.queue_kind,i.raw_bytes,e.status
                           FROM hookstride_data.event_plan_holds h
                           JOIN hookstride_data.event_plan_hold_items i ON i.hold_id=h.id
                           JOIN hookstride_data.events e ON e.id=i.event_id
                           WHERE h.receipt_key='held-mixed' ORDER BY i.queue_kind"""
                    )
                    rows=cursor.fetchall()
                    self.assertEqual([(row[2],row[3],row[4]) for row in rows],
                                     [("http",65537,"held_for_credits"),
                                      ("polling",65537,"held_for_credits")])
                    self.assertEqual(rows[0][0],rows[1][0])
                    held_ids=[row[1] for row in rows]
                    cursor.execute("SELECT count(*) FROM hookstride_data.polling_items")
                    self.assertEqual(cursor.fetchone()[0],0)
                    cursor.execute("SELECT count(*) FROM hookstride_data.delivery_outbox")
                    self.assertEqual(cursor.fetchone()[0],0)
                    cursor.execute(
                        "SELECT count(*) FROM hookstride_data.event_plan_meter_receipts "
                        "WHERE receipt_id=ANY(%s)",
                        (held_ids,),
                    )
                    self.assertEqual(cursor.fetchone()[0],0)
                sweep(deferred=1)
                second_purchase=self.make_purchase(units=100_000)
                with patch(
                    "apps.billing.event_plan_runtime.activation_runtime_ready",return_value=True,
                ):
                    activate_paid_event_plan(
                        workspace_id=self.project.account_id,purchase_id=second_purchase.pk,
                        target_id=self.target,
                    )
                with connection.cursor() as cursor:
                    cursor.execute(
                        "SELECT next_check_at<=clock_timestamp() "
                        "FROM hookstride_data.event_plan_hold_schedule WHERE hold_id=%s",
                        (rows[0][0],),
                    )
                    self.assertEqual(cursor.fetchone(),(True,))
                sweep(released=1)
                invoke("hold-polling-released")
                with connection.cursor() as cursor:
                    cursor.execute(
                        """SELECT e.id,e.status,m.units,m.payload_bytes,
                                  o.event_id IS NOT NULL,pull.event_id IS NOT NULL
                           FROM hookstride_data.events e
                           JOIN hookstride_data.event_plan_meter_receipts m ON m.receipt_id=e.id
                           LEFT JOIN hookstride_data.delivery_outbox o ON o.event_id=e.id
                           LEFT JOIN hookstride_data.polling_items pull ON pull.event_id=e.id
                           WHERE e.id=ANY(%s) ORDER BY e.id""",(held_ids,),
                    )
                    funded={row[0]:row[1:] for row in cursor.fetchall()}
                    self.assertEqual(funded[held_ids[0]],("pending",2,65537,True,False))
                    self.assertEqual(funded[held_ids[1]],("pending",2,65537,False,True))
                    cursor.execute(
                        """SELECT position,versioned_acceptance_xid=(
                          SELECT versioned_acceptance_xid
                          FROM hookstride_data.event_plan_meter_receipts
                          WHERE receipt_id=%s) FROM hookstride_data.polling_items
                          WHERE event_id=%s""",
                        (held_ids[1],held_ids[1]),
                    )
                    self.assertEqual(cursor.fetchone(),(1,True))
                    cursor.execute(
                        "SELECT active_items,active_bytes FROM hookstride_data.credit_hold_runtime "
                        "WHERE singleton",
                    )
                    self.assertEqual(cursor.fetchone(),(0,0))
                with connect(polling_dsn,autocommit=True) as poller:
                    rows=poller.execute(
                        "SELECT * FROM hookstride_data.poll_runtime_lease_batch"
                        "(%s,%s,%s,%s,10,4194304)",
                        (poll_key,self.project.pk,second,polling_consumer),
                    ).fetchall()
                    self.assertEqual([(row[0],row[1]) for row in rows],[(1,held_ids[1])])
                    row=rows[0]
                    self.assertEqual(poller.execute(
                        "SELECT hookstride_data.poll_runtime_lease_ack(%s,%s,%s,%s,%s,%s)",
                        (poll_key,self.project.pk,second,polling_consumer,row[5],row[0]),
                    ).fetchone()[0],1)
                with connection.cursor() as cursor:
                    cursor.execute(
                        "SELECT count(*) FROM hookstride_data.event_plan_meter_receipts "
                        "WHERE receipt_id=ANY(%s)",(held_ids,),
                    )
                    self.assertEqual(cursor.fetchone()[0],2)
            if foreign_event:
                with connection.cursor() as cursor:
                    cursor.execute(
                        """SELECT status,payload='{"tenant":"foreign-fixture"}'::jsonb
                           FROM hookstride_data.events WHERE id=%s""",
                        (foreign_event,),
                    )
                    self.assertEqual(cursor.fetchone(),("delivered",True))
                    cursor.execute(
                        "SELECT count(*) FROM hookstride_data.event_plan_meter_receipts "
                        "WHERE project_id=%s",(foreign_project,),
                    )
                    self.assertEqual(cursor.fetchone()[0],0)
                    cursor.execute(
                        "SELECT count(*) FROM hookstride_data.acceptance_receipts "
                        "WHERE project_id=%s",
                        (foreign_project,),
                    )
                    self.assertEqual(cursor.fetchone()[0],0)
        finally:
            with connection.cursor() as cursor:
                if mode in ("polling","hold-polling"):
                    cursor.execute("DROP OWNED BY event_plan_polling_fixture")
                    cursor.execute("DROP ROLE event_plan_polling_fixture")
                if mode in ("hold","hold-polling"):
                    cursor.execute("DROP OWNED BY event_plan_hold_worker_fixture")
                    cursor.execute("DROP ROLE event_plan_hold_worker_fixture")
                cursor.execute("DROP OWNED BY event_plan_outbound_fixture")
                cursor.execute("DROP ROLE event_plan_outbound_fixture")

    def _assert_expired_versioned_hold(self,destination,process,sweep):
        # An actual historical held record with an already elapsed 24h clock;
        # production acceptance never receives a caller-supplied clock.
        hold_id,event_id=uuid4(),uuid4()
        old=timezone.now()-timedelta(hours=25)
        deadline=old+timedelta(days=1)
        digest=hashlib.sha256(b"historical synthetic hold").digest()
        with transaction.atomic(),connection.cursor() as cursor:
            cursor.execute(
                """INSERT INTO hookstride_data.event_plan_holds
                   (id,workspace_id,project_id,target_id,runtime_manifest_digest,receipt_scope,
                    receipt_key,fingerprint,items,stored_bytes,accepted_at,expires_at)
                   VALUES(%s,%s,%s,%s,%s,%s,'historical-hold',%s,1,1024,%s,%s)""",
                (hold_id,self.project.account_id,self.project.pk,self.target,"b"*64,
                 str(destination),digest,old,deadline),
            )
            cursor.execute(
                """INSERT INTO hookstride_data.events
                   (id,project_id,destination_id,event_type,payload,status,created_at,
                    credit_hold_expires_at,versioned_hold_id)
                   VALUES(%s,%s,%s,'fixture.expired','{"private":"synthetic"}',
                          'held_for_credits',%s,%s,%s)""",
                (event_id,self.project.pk,destination,old,deadline,hold_id),
            )
            cursor.execute(
                """INSERT INTO hookstride_data.event_plan_hold_items
                   (hold_id,event_id,destination_id,raw_bytes,body_digest)
                   SELECT %s,id,destination_id,23,sha256(convert_to(payload::text,'UTF8'))
                   FROM hookstride_data.events WHERE id=%s""",
                (hold_id,event_id),
            )
            cursor.execute(
                """INSERT INTO hookstride_data.acceptance_receipts
                   (project_id,scope,idempotency_key,fingerprint,result)
                   VALUES(%s,%s,'historical-hold',%s,jsonb_build_array(jsonb_build_object(
                     'id',%s::uuid,'endpoint',%s::uuid,'event_type','fixture.expired',
                     'status','held_for_credits','credit_hold_expires_at',%s::timestamptz)))""",
                (self.project.pk,str(destination),digest,event_id,destination,deadline),
            )
            cursor.execute(
                "UPDATE hookstride_data.credit_hold_runtime "
                "SET active_items=1,active_bytes=1024 WHERE singleton",
            )
            cursor.execute(
                "INSERT INTO hookstride_data.event_plan_hold_schedule(hold_id,next_check_at) "
                "VALUES(%s,%s)",
                (hold_id,deadline),
            )
        sweep(expired=1)
        for _ in range(2):
            self.assertEqual(process(hold_id),"expired")
        with connection.cursor() as cursor:
            cursor.execute(
                """SELECT e.status,e.payload='null'::jsonb,
                          (SELECT count(*) FROM hookstride_data.event_plan_meter_receipts m
                            WHERE m.receipt_id=e.id),
                          (SELECT count(*) FROM hookstride_data.delivery_outbox o
                            WHERE o.event_id=e.id)
                   FROM hookstride_data.events e WHERE e.id=%s""",(event_id,),
            )
            self.assertEqual(cursor.fetchone(),("expired_for_credits",True,0,0))
            cursor.execute(
                "SELECT active_items,active_bytes FROM hookstride_data.credit_hold_runtime "
                        "WHERE singleton",
            )
            self.assertEqual(cursor.fetchone(),(0,0))

    def test_versioned_outbound_hold_tls_release_and_expiry(self):
        purchase=self.make_purchase()
        with transaction.atomic():
            self.stamp_fixture_activation(purchase)
            lot=self.publish_fixture_lot(purchase)
        for index in range(6249):
            if index%500==0:
                with connection.cursor() as cursor:
                    cursor.execute(
                        """UPDATE hookstride_data.event_plan_meter_lots
                           SET authority_until=clock_timestamp()+interval '100 seconds'
                           WHERE lot_id=%s""",(lot,),
                    )
            self.assertEqual(self.debit(),("payload-64kib-v1",4,False))
        self.assertEqual(self.debit(size=131073),("payload-64kib-v1",3,False))
        self._run_restricted_outbound("hold")
        self.assertEqual(self.consumed(lot),25000)

    def test_versioned_free_held_receipt_released_by_actual_paid_activation(self):
        period=self._activate_free()
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT lot_id FROM hookstride_data.event_plan_meter_lots WHERE free_period_id=%s",
                (period.pk,),
            )
            lot=cursor.fetchone()[0]
        for index in range(12499):
            if index%500==0:
                with connection.cursor() as cursor:
                    cursor.execute(
                        """UPDATE hookstride_data.event_plan_meter_lots
                           SET authority_until=least(clock_timestamp()+interval '100 seconds',
                                                     period_ends_at)
                           WHERE lot_id=%s""",(lot,),
                    )
            self.assertEqual(self.debit(),("payload-64kib-v1",4,False))
        self.assertEqual(self.debit(size=131073),("payload-64kib-v1",3,False))
        self._run_restricted_outbound("hold")
        period.refresh_from_db()
        self.assertEqual((period.seal_reason,period.consumed),("paid_transition",49999))
        self.assertIsNotNone(period.transition_purchase_id)
        with connection.cursor() as cursor:
            cursor.execute(
                """SELECT f.retention_days,m.units
                   FROM hookstride_data.event_plan_funded_retention f
                   JOIN hookstride_data.events e ON e.id=f.event_id
                   JOIN hookstride_data.event_plan_meter_receipts m ON m.receipt_id=e.id
                   WHERE e.idempotency_key='held-stable'""",
            )
            self.assertEqual(cursor.fetchone(),(30,2))

    def test_versioned_polling_funded_https_and_actual_lease_ack(self):
        purchase=self.make_purchase()
        with transaction.atomic():
            self.stamp_fixture_activation(purchase)
            lot=self.publish_fixture_lot(purchase)
        for index in range(6248):
            if index%500==0:
                with connection.cursor() as cursor:
                    cursor.execute(
                        """UPDATE hookstride_data.event_plan_meter_lots
                           SET authority_until=clock_timestamp()+interval '90 seconds'
                           WHERE lot_id=%s""",(lot,),
                    )
            self.assertEqual(self.debit(),("payload-64kib-v1",4,False))
        self._run_restricted_outbound("polling")
        self.assertEqual(self.consumed(lot),25000)

    def test_versioned_mixed_http_polling_hold_releases_no_position_before_funding(self):
        purchase=self.make_purchase()
        with transaction.atomic():
            self.stamp_fixture_activation(purchase)
            lot=self.publish_fixture_lot(purchase)
        for index in range(6249):
            if index%500==0:
                with connection.cursor() as cursor:
                    cursor.execute(
                        """UPDATE hookstride_data.event_plan_meter_lots
                           SET authority_until=clock_timestamp()+interval '100 seconds'
                           WHERE lot_id=%s""",(lot,),
                    )
            self.assertEqual(self.debit(),("payload-64kib-v1",4,False))
        self.assertEqual(self.debit(size=131073),("payload-64kib-v1",3,False))
        self._run_restricted_outbound("hold-polling")
        self.assertEqual(self.consumed(lot),25000)

    def _assert_commissioned_retention(self,cfg,destination):
        worker="event_plan_retention_fixture_worker"
        legacy="event_plan_retention_fixture_legacy"
        publisher="event_plan_retention_fixture_publisher"
        historical=uuid4()
        with connection.cursor() as cursor:
            cursor.execute(
                """SELECT e.id,f.retention_days,
                          hookstride_data.event_plan_retention_elapsed(
                            f.funded_at,f.funded_at,f.retention_days,
                            f.funded_at+interval '89 days'),
                          hookstride_data.event_plan_retention_elapsed(
                            f.funded_at,f.funded_at,f.retention_days,f.funded_at+interval '91 days')
                   FROM hookstride_data.events e
                   JOIN hookstride_data.event_plan_funded_retention f ON f.event_id=e.id
                   WHERE e.idempotency_key='retention-funded'""",
            )
            event_id,retention,before,after=cursor.fetchone()
            self.assertEqual((retention,before,after),(90,False,True))
            cursor.execute(
                "UPDATE hookstride_data.events SET status='delivered' WHERE id=%s",(event_id,),
            )
            cursor.execute(
                "DELETE FROM hookstride_data.delivery_outbox WHERE event_id=%s",(event_id,),
            )
            cursor.execute(
                """INSERT INTO hookstride_data.events
                   (id,project_id,destination_id,event_type,payload,status,created_at)
                   VALUES(%s,%s,%s,'fixture.legacy.retention','{"old":true}','delivered',
                          clock_timestamp()-interval '3 days')""",
                (historical,self.project.pk,destination),
            )
            cursor.execute(
                "UPDATE hookstride_data.projects SET log_retention_days=1 WHERE id=%s",
                (self.project.pk,),
            )
        with self.assertRaises(DatabaseError),connection.cursor() as cursor:
            cursor.execute("DELETE FROM hookstride_data.events WHERE id=%s",(event_id,))
        with self.assertRaises(DatabaseError),connection.cursor() as cursor:
            cursor.execute(
                "UPDATE hookstride_data.events SET payload='null'::jsonb WHERE id=%s",(event_id,),
            )
        with connection.cursor() as cursor:
            cursor.execute((ROOT/"dataplane/delivery_claim_authority_draft.sql").read_text())
            for login in (worker,legacy,publisher):
                cursor.execute(
                    f"CREATE ROLE {login} LOGIN NOINHERIT PASSWORD 'synthetic-retention-only'",
                )
                cursor.execute(f"GRANT USAGE ON SCHEMA hookstride_data TO {login}")
        try:
            with connection.cursor() as cursor:
                for login in (worker,legacy):
                    cursor.execute(
                        "GRANT SELECT ON hookstride_data.projects,hookstride_data.destinations,"
                        "hookstride_data.destination_delivery,hookstride_data.delivery_outbox,"
                        f"hookstride_data.events TO {login}",
                    )
                    cursor.execute(
                         "GRANT UPDATE(lease_token,available_at,completed_attempts,"
                        "payload_contract_snapshot) "
                        f"ON hookstride_data.delivery_outbox TO {login}",
                    )
                    cursor.execute(f"GRANT DELETE ON hookstride_data.delivery_outbox TO {login}")
                    cursor.execute(f"GRANT INSERT ON hookstride_data.delivery_attempts TO {login}")
                    cursor.execute(f"GRANT UPDATE(status) ON hookstride_data.events TO {login}")
                cursor.execute("GRANT INSERT,SELECT,UPDATE ON hookstride_data.destination_delivery "
                               f"TO {publisher}")
                cursor.execute("GRANT EXECUTE ON FUNCTION "
                               f"hookstride_data.prune_commissioned_history(uuid) TO {worker}")
                cursor.execute(
                    "INSERT INTO hookstride_data.compatible_delivery_logins SELECT oid "
                    "FROM pg_roles WHERE rolname=%s",(worker,),
                )
                cursor.execute(
                    "UPDATE hookstride_data.projects SET delivery_publisher_login="
                    "%s::regrole::oid WHERE id=%s",(publisher,self.project.pk),
                )
                cursor.execute(
                    "SELECT hookstride_data.commission_delivery_claim_login(%s,%s::name,%s::name)",
                    (self.project.pk,worker,legacy),
                )
                cursor.execute(
                    "SELECT delivery_authority_epoch FROM hookstride_data.projects WHERE id=%s",
                    (self.project.pk,),
                )
                epoch=cursor.fetchone()[0]
            dsn=make_conninfo(
                host=cfg["HOST"],port=cfg["PORT"],dbname=cfg["NAME"],user=worker,
                password="synthetic-retention-only",sslmode="disable",
            )
            with connect(dsn,autocommit=True) as worker_connection:
                worker_connection.execute(
                    "SELECT set_config('hookstride.delivery_epoch',%s,false)",(str(epoch),),
                )
                with self.assertRaises(Error):
                    worker_connection.execute(
                        "SELECT count(*) FROM hookstride_data.event_plan_funded_retention",
                    )
                with self.assertRaises(Error):
                    worker_connection.execute(
                        "SELECT * FROM hookstride_data.prune_commissioned_history(%s)",(uuid4(),),
                    )
                self.assertEqual(worker_connection.execute(
                    "SELECT events_deleted FROM hookstride_data.prune_commissioned_history(%s)",
                    (self.project.pk,),
                ).fetchone(),(1,))
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT id FROM hookstride_data.events WHERE id=ANY(%s) ORDER BY id",
                    ([event_id,historical],),
                )
                self.assertEqual(cursor.fetchall(),[(event_id,)])
        finally:
            with connection.cursor() as cursor:
                for login in (worker,legacy,publisher):
                    cursor.execute(f"DROP OWNED BY {login}")
                    cursor.execute(f"DROP ROLE {login}")

    def test_funded_team_retention_uses_actual_receipt_before_period_expiry(self):
        # Reconstruct an exact historical synthetic payment, using the real
        # catalog quote terms but no historical provider call or disabled guard.
        flex=self.make_purchase()
        with transaction.atomic():
            self.stamp_fixture_activation(flex)
            flex_lot=self.publish_fixture_lot(flex)
        with patch(RUNTIME,return_value=True),patch(
            RATE,return_value=RateObservation(Decimal("10"),timezone.now()),
        ):
            response=self.quote("team",250_000)
        self.assertEqual(response.status_code,201,response.data)
        current=EventPlanCheckoutQuote.objects.get(pk=response.data["quote_id"])
        historical=timezone.now()-timedelta(days=30)
        policy=EventPlanCheckoutPolicy.objects.create(
            plan_code="team",revision=2,approval_reference="synthetic-historical-team",
            approved_at=historical-timedelta(hours=2),
            effective_from=historical-timedelta(hours=1),
            effective_until=historical+timedelta(hours=1),
            catalog_revision=current.policy.catalog_revision,
            terms_version=current.policy.terms_version,settlement_currency=current.currency,
            fx_source=current.policy.fx_source,tax_mode=current.policy.tax_mode,
            integration_identity=current.policy.integration_identity,
            runtime_manifest_digest=current.policy.runtime_manifest_digest,
        )
        quote=EventPlanCheckoutQuote(
            workspace_id=current.workspace_id,project_id=current.project_id,
            owner_id=current.owner_id,policy=policy,preview_digest=uuid4().hex*2,
            owner_identity=current.owner_identity,selection=current.selection,
            amount_usd_cents=current.amount_usd_cents,amount_minor=current.amount_minor,
            currency=current.currency,fx_ghs_per_usd=current.fx_ghs_per_usd,
            fx_observed_at=historical-timedelta(seconds=2),
            issued_at=historical-timedelta(seconds=1),expires_at=historical+timedelta(minutes=5),
        )
        quote.terms_digest=digest(terms_for(quote))
        quote.save()
        with patch("django.utils.timezone.now",return_value=historical):
            record=BillingRecord.objects.create(
                subscription=self.project.subscription,provider="direct",
                external_id=f"whr-plan-v2-{uuid4().hex}",plan_code="team",
                amount_minor=quote.amount_minor,currency=quote.currency,
                status="succeeded",provider_status="success",occurred_at=historical,
                reserved_plan=snapshot_plan(plan_price_snapshot(quote)),
                purchase_terms=versioned_purchase_terms(quote),
            )
            intent=BillingCheckoutIntent.objects.create(
                subscription=self.project.subscription,owner=self.owner,charge=record,
                key_digest=uuid4().hex*2,request_digest=uuid4().hex*2,
                integration_identity=policy.integration_identity,state="ready",
                authorization_url="https://example.invalid/synthetic",
            )
        quote.intent=intent
        quote.save(update_fields=["intent"])
        purchase=EventPlanPurchase.objects.create(
            workspace_id=current.workspace_id,quote=quote,record=record,plan_code="team",
            credit_units=250_000,project_limit=10,retention_days=90,
            payload_policy="payload-64kib-v1",provider_paid_at=historical,verified_at=historical,
            activation_deadline=historical+timedelta(minutes=15),
        )
        with connection.cursor() as cursor:
            cursor.execute((ROOT/"dataplane/versioned_outbound_acceptance_witness.sql").read_text())
            for filename in (
                "polling_control_authority.sql","polling_runtime_authority.sql",
                "polling_role_readiness.sql","polling_lease_schema.sql","polling_leases.sql",
                "polling_projection.sql","event_plan_polling.sql",
            ):
                cursor.execute((ROOT/"dataplane"/filename).read_text())
            cursor.execute((ROOT/"dataplane/event_plan_holds.sql").read_text())
            cursor.execute((ROOT/"dataplane/event_plan_outbound_acceptance.sql").read_text())
            cursor.execute((ROOT/"dataplane/event_plan_funded_retention.sql").read_text())
        with transaction.atomic(),connection.cursor() as cursor:
            purchase.activated_at=timezone.now()-timedelta(days=30)+timedelta(seconds=4)
            purchase.period_starts_at=purchase.activated_at
            purchase.period_ends_at=purchase.activated_at+timedelta(hours=720)
            purchase.activation_digest=hashlib.sha256(purchase.pk.bytes).hexdigest()
            purchase.save(update_fields=[
                "activated_at","period_starts_at","period_ends_at","activation_digest",
            ])
            team_lot=self.publish_fixture_lot(purchase)
        with transaction.atomic(),connection.cursor() as cursor:
            scope=(self.project.account_id,self.project.pk,self.target)
            cursor.execute(
                "SELECT hookstride_data.event_plan_lock_retention_plan(%s,%s)",
                (scope[0],scope[2]),
            )
            team_receipt,flex_receipt=uuid4(),uuid4()
            self.assertEqual(self.debit(receipt_id=team_receipt,size=1),("payload-64kib-v1",1,False))
            # Exercise the real adjacent part trigger for a Flex-funded receipt
            # while Team owns the period. No fabricated consumed counter.
            cursor.execute(
                """INSERT INTO hookstride_data.event_plan_meter_receipts(
                   workspace_id,project_id,receipt_id,target_id,kind,payload_bytes,
                   fingerprint_sha256,policy,units)
                   VALUES(%s,%s,%s,%s,'outbound',1,%s,'payload-64kib-v1',1)""",
                (scope[0],scope[1],flex_receipt,scope[2],"a"*64),
            )
            cursor.execute(
                """INSERT INTO hookstride_data.event_plan_meter_parts(
                   workspace_id,project_id,receipt_id,lot_id,policy,units,
                   consumed_before,consumed_after)
                   VALUES(%s,%s,%s,%s,'payload-64kib-v1',1,0,1)""",
                (scope[0],scope[1],flex_receipt,flex_lot),
            )
            cursor.execute(
                """SELECT bool_and(accepted_at<%s) FROM hookstride_data.event_plan_meter_receipts
                   WHERE receipt_id IN (%s,%s)""",
                (purchase.period_ends_at,team_receipt,flex_receipt),
            )
            self.assertTrue(cursor.fetchone()[0])
            cursor.execute(
                "SELECT pg_sleep(greatest(0,extract(epoch FROM %s-clock_timestamp()))+0.1)",
                (purchase.period_ends_at,),
            )
            for receipt in (team_receipt,flex_receipt):
                cursor.execute(
                    "SELECT hookstride_data.event_plan_effective_retention(%s,%s,%s,%s)",
                    (scope[0],scope[1],receipt,scope[2]),
                )
                self.assertEqual(cursor.fetchone()[0],90)
        self.assertEqual(self.consumed(team_lot),1)
        self.assertEqual(self.consumed(flex_lot),1)

    def test_retention_elapsed_is_fixed_utc_seconds_across_dst(self):
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute((ROOT/"dataplane/versioned_outbound_acceptance_witness.sql").read_text())
            for filename in (
                "polling_control_authority.sql","polling_runtime_authority.sql",
                "polling_role_readiness.sql","polling_lease_schema.sql","polling_leases.sql",
                "polling_projection.sql","event_plan_polling.sql",
            ):
                cursor.execute((ROOT/"dataplane"/filename).read_text())
            cursor.execute((ROOT/"dataplane/event_plan_holds.sql").read_text())
            cursor.execute((ROOT/"dataplane/event_plan_outbound_acceptance.sql").read_text())
            cursor.execute((ROOT/"dataplane/event_plan_funded_retention.sql").read_text())
            for zone in ("UTC","America/New_York"):
                cursor.execute("SELECT set_config('TimeZone',%s,true)",(zone,))
                for days in (7,30,90):
                    cursor.execute(
                        """SELECT hookstride_data.event_plan_retention_elapsed(
                              funded,funded,%s,funded+make_interval(secs=>%s)),
                            hookstride_data.event_plan_retention_elapsed(
                              funded,funded,%s,funded+make_interval(secs=>%s))
                           FROM (SELECT timestamptz '2026-03-05 12:00:00-05' funded) x""",
                        (days,days*86400-1,days,days*86400+1),
                    )
                    self.assertEqual(cursor.fetchone(),(False,True))

    def test_normal_versioned_hold_runtime_releases_actual_held_receipt(self):
        from urllib.parse import quote, urlencode

        from apps.webhooks.models import APIKey

        destination=Endpoint.objects.create(
            project=self.project,name="Normal hold receiver",url="https://example.invalid/hold",
        )
        key=hashlib.sha256(b"whrk_synthetic_normal_hold").digest()
        APIKey.objects.create(
            project=self.project,name="Normal hold source",prefix="normal-hold-src",
            key_hash=key.hex(),last_four="hold",
        )
        self.addCleanup(self._drop_router_fixture_role)
        with connection.cursor() as cursor:
            for filename in (
                "versioned_outbound_acceptance_witness.sql",
                "polling_control_authority.sql","polling_runtime_authority.sql",
                "polling_role_readiness.sql","polling_lease_schema.sql","polling_leases.sql",
                "polling_projection.sql","event_plan_polling.sql","event_plan_holds.sql",
                "event_plan_outbound_acceptance.sql","event_plan_funded_retention.sql",
                "event_plan_inbound_acceptance.sql","event_plan_inbound_holds.sql",
                "versioned_billing_router.sql","versioned_billing_role_heartbeat.sql",
                "versioned_billing_connection_identity.sql","versioned_hold_worker_runtime.sql",
            ):
                cursor.execute((ROOT/"dataplane"/filename).read_text())
            cursor.execute(
                "INSERT INTO hookstride_data.destinations(project_id,id) VALUES(%s,%s)",
                (self.project.pk,destination.pk),
            )
            cursor.execute(
                "INSERT INTO hookstride_data.api_keys(digest,project_id,scopes) VALUES(%s,%s,NULL)",
                (key,self.project.pk),
            )
            roles={
                "billing_hold_base_fixture":("versioned_billing_connection_identity()",),
                "event_plan_normal_hold_fixture":(
                    "versioned_billing_connection_identity()",
                    "event_plan_hold_heartbeat(uuid,text)",
                    "event_plan_due_holds(uuid,text,integer,boolean)",
                    "process_event_plan_hold(uuid,uuid,boolean)",
                    "event_plan_defer_hold(uuid,uuid)",
                ),
                "event_plan_outbound_fixture":(
                    "versioned_billing_connection_identity()",
                    "versioned_billing_role_heartbeat(text,uuid,text)",
                    "event_plan_accept_outbound(bytea,text,text,text,jsonb,uuid,boolean)",
                ),
            }
            for role,signatures in roles.items():
                cursor.execute(
                    f"CREATE ROLE {role} LOGIN NOINHERIT PASSWORD 'synthetic-normal-hold'",
                )
                cursor.execute(f"GRANT USAGE ON SCHEMA hookstride_data TO {role}")
                for signature in signatures:
                    cursor.execute(f"GRANT EXECUTE ON FUNCTION hookstride_data.{signature} "
                                   f"TO {role}")
            cursor.execute(
                """INSERT INTO hookstride_data.versioned_billing_connection_pin
                   (singleton,base_login_oid,target_id,runtime_manifest_digest,database_oid,
                    system_identifier_sha256,server_address,server_port,commissioning_until)
                   SELECT true,'billing_hold_base_fixture'::regrole::oid,%s,%s,d.oid,
                      encode(sha256(convert_to(c.system_identifier::text,'UTF8')),'hex'),
                      inet_server_addr(),inet_server_port(),clock_timestamp()+interval '1 hour'
                   FROM pg_database d CROSS JOIN pg_control_system() c
                   WHERE d.datname=current_database()""",(self.target,"b"*64),
            )
            for kind,role in (
                ("hold_worker","event_plan_normal_hold_fixture"),
                ("outbound","event_plan_outbound_fixture"),
            ):
                cursor.execute(
                    """INSERT INTO hookstride_data.versioned_billing_role_commission
                       (kind,login_oid,target_id,runtime_manifest_digest,commissioning_until)
                       VALUES(%s,%s::regrole::oid,%s,%s,clock_timestamp()+interval '1 hour')""",
                    (kind,role,self.target,"b"*64),
                )
            cursor.execute(
                """INSERT INTO hookstride_data.event_plan_outbound_runtime
                   (singleton,login_oid,target_id,runtime_manifest_digest,authority_until)
                   VALUES(true,'event_plan_outbound_fixture'::regrole::oid,%s,%s,
                          clock_timestamp()-interval '1 second')""",(self.target,"b"*64),
            )
            cursor.execute(
                """INSERT INTO hookstride_data.event_plan_hold_runtime
                   VALUES(true,%s,'event_plan_normal_hold_fixture'::regrole::oid,%s,
                          clock_timestamp()-interval '1 second',
                          clock_timestamp()+interval '10 minutes')""",(self.target,"b"*64),
            )
        period=self._activate_free()
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT lot_id FROM hookstride_data.event_plan_meter_lots WHERE free_period_id=%s",
                (period.pk,),
            )
            lot=cursor.fetchone()[0]
        for index in range(12499):
            if index%500==0:
                with connection.cursor() as cursor:
                    cursor.execute(
                        """UPDATE hookstride_data.event_plan_meter_lots
                           SET authority_until=least(clock_timestamp()+interval '100 seconds',
                                                     period_ends_at) WHERE lot_id=%s""",(lot,),
                    )
            self.assertEqual(self.debit(),("payload-64kib-v1",4,False))
        self.assertEqual(self.debit(size=131073),("payload-64kib-v1",3,False))
        cfg=connection.settings_dict
        ca=os.environ["HOOKSTRIDE_BILLING_ROUTER_TEST_CA"]
        self.assertTrue(Path(ca).is_file())
        def tls(role):
            query=urlencode({"sslmode":"verify-full","sslrootcert":ca})
            return (f"postgresql://{role}:synthetic-normal-hold@{cfg['HOST']}:{cfg['PORT']}/"
                    f"{quote(cfg['NAME'],safe='')}?{query}")
        runner=os.environ["HOOKSTRIDE_VERSIONED_OUTBOUND_TEST_BINARY"]
        def run(mode,event_id=""):
            result=subprocess.run(
                [runner,"-test.run","^TestCommissionedVersionedHoldRuntimeActualHTTPS$","-test.v"],
                timeout=35,check=False,capture_output=True,text=True,
                env={
                    "PATH":os.defpath,"RUNNER_ENVIRONMENT":"github-hosted",
                    "HOOKSTRIDE_NORMAL_HOLD_BASE_DSN":tls("billing_hold_base_fixture"),
                    "HOOKSTRIDE_NORMAL_HOLD_WORKER_DSN":tls("event_plan_normal_hold_fixture"),
                    "HOOKSTRIDE_NORMAL_HOLD_OUTBOUND_DSN":tls("event_plan_outbound_fixture"),
                    "HOOKSTRIDE_NORMAL_HOLD_TARGET":str(self.target),
                    "HOOKSTRIDE_NORMAL_HOLD_DESTINATION":str(destination.pk),
                    "HOOKSTRIDE_NORMAL_HOLD_MODE":mode,
                    "HOOKSTRIDE_NORMAL_HOLD_EVENT_ID":str(event_id),
                },
            )
            self.assertEqual(result.returncode,0,result.stdout[-3000:])
            self.assertIn("--- PASS: TestCommissionedVersionedHoldRuntimeActualHTTPS",result.stdout)
        run("accept")
        with connection.cursor() as cursor:
            cursor.execute(
                """SELECT h.state,i.event_id,e.status
                   FROM hookstride_data.event_plan_holds h
                   JOIN hookstride_data.event_plan_hold_items i ON i.hold_id=h.id
                   JOIN hookstride_data.events e ON e.id=i.event_id
                   WHERE h.receipt_key='actual-normal-hold'""",
            )
            state,event_id,status=cursor.fetchone()
            self.assertEqual((state,status),("held","held_for_credits"))
            cursor.execute(
                "SELECT count(*) FROM hookstride_data.delivery_outbox WHERE event_id=%s",
                (event_id,),
            )
            self.assertEqual(cursor.fetchone(),(0,))
        self.assertEqual(self.consumed(lot),49999)
        purchase=self.make_purchase()
        with patch("apps.billing.event_plan_runtime.activation_runtime_ready",return_value=True):
            activate_paid_event_plan(
                workspace_id=self.project.account_id,purchase_id=purchase.pk,target_id=self.target,
            )
        run("release",event_id)
        period.refresh_from_db()
        self.assertEqual((period.seal_reason,period.consumed),("paid_transition",49999))
        with connection.cursor() as cursor:
            cursor.execute(
                """SELECT e.status,r.units,o.event_id=e.id
                   FROM hookstride_data.events e
                   JOIN hookstride_data.event_plan_meter_receipts r ON r.receipt_id=e.id
                   JOIN hookstride_data.delivery_outbox o ON o.event_id=e.id WHERE e.id=%s""",
                (event_id,),
            )
            self.assertEqual(cursor.fetchone(),("pending",2,True))

    def test_restricted_versioned_router_lineage_and_legacy_commit_fence(self):
        from urllib.parse import quote, urlencode

        from apps.api_keys.capabilities import scoped_go_digest
        from apps.controlplane.go_versioned_scope_refresh import _owner_pin, refresh_workspace_scope
        from apps.webhooks.models import APIKey

        # Install only in the disposable same-DB fixture, before any authority.
        role="event_plan_router_fixture"
        password="synthetic-event-plan-router"
        digest_key=hashlib.sha256(b"whrk_synthetic_router_key").digest()
        legacy_key=APIKey.objects.create(
            project=self.project,name="Router legacy source",prefix="router-src-key",
            key_hash=digest_key.hex(),last_four="test",
        )
        scoped_hash=hashlib.sha256(b"synthetic-scoped-source-key").digest()
        scoped_digest=scoped_go_digest(scoped_hash)
        scoped_key=APIKey.objects.create(
            project=self.project,name="Router scoped source",prefix="router-src-scope",
            key_hash=scoped_hash.hex(),last_four="test",scopes=["events:write"],
            expires_at=timezone.now()+timedelta(hours=1),
        )
        destination=Endpoint.objects.create(
            project=self.project,name="Router witness",
            url="https://example.invalid/router",
        )
        with connection.cursor() as cursor:
            cursor.execute((ROOT/"dataplane/versioned_outbound_acceptance_witness.sql").read_text())
            for filename in (
                "polling_control_authority.sql","polling_runtime_authority.sql",
                "polling_role_readiness.sql","polling_lease_schema.sql","polling_leases.sql",
                "polling_projection.sql","event_plan_polling.sql","event_plan_holds.sql",
                "event_plan_outbound_acceptance.sql","event_plan_funded_retention.sql",
                "event_plan_inbound_acceptance.sql","event_plan_inbound_holds.sql",
                "event_plan_scope_publisher.sql",
                "versioned_billing_router.sql","versioned_billing_role_heartbeat.sql",
                "versioned_billing_connection_identity.sql",
                "versioned_billing_operational_readiness.sql",
                "versioned_billing_operational_status.sql",
            ):
                cursor.execute((ROOT/"dataplane"/filename).read_text())
            cursor.execute(
                "INSERT INTO hookstride_data.destinations(project_id,id) VALUES(%s,%s)",
                (self.project.pk,destination.pk),
            )
            cursor.execute(
                "INSERT INTO hookstride_data.api_keys(digest,project_id,scopes) "
                "VALUES(%s,%s,NULL)",(digest_key,self.project.pk),
            )
            cursor.execute(
                """INSERT INTO hookstride_data.api_keys(digest,project_id,scopes,expires_at)
                   VALUES(%s,%s,ARRAY['events:write'],%s)""",
                (scoped_digest,self.project.pk,timezone.now()+timedelta(seconds=90)),
            )
            cursor.execute(
                "CREATE ROLE event_plan_router_fixture LOGIN NOINHERIT "
                "PASSWORD 'synthetic-event-plan-router'",
            )
        self.addCleanup(self._drop_router_fixture_role)
        with connection.cursor() as cursor:
            cursor.execute("GRANT USAGE ON SCHEMA hookstride_data TO event_plan_router_fixture")
            cursor.execute(
                "CREATE ROLE billing_base_fixture LOGIN NOINHERIT "
                "PASSWORD 'synthetic-billing-base'",
            )
            cursor.execute("GRANT USAGE ON SCHEMA hookstride_data TO billing_base_fixture")
            cursor.execute(
                "GRANT EXECUTE ON FUNCTION hookstride_data."
                    "versioned_billing_connection_identity() "
                "TO billing_base_fixture,event_plan_router_fixture",
            )
            cursor.execute(
                """INSERT INTO hookstride_data.versioned_billing_connection_pin
                   (singleton,base_login_oid,target_id,runtime_manifest_digest,database_oid,
                    system_identifier_sha256,server_address,server_port,commissioning_until)
                   SELECT true,'billing_base_fixture'::regrole::oid,%s,%s,d.oid,
                      encode(sha256(convert_to(c.system_identifier::text,'UTF8')),'hex'),
                      inet_server_addr(),inet_server_port(),clock_timestamp()+interval '1 hour'
                   FROM pg_database d CROSS JOIN pg_control_system() c
                   WHERE d.datname=current_database()""",(self.target,"b"*64),
            )

            for signature in (
                "versioned_billing_router_heartbeat(uuid,text)",
                "versioned_billing_route_key(bytea)",
                "versioned_billing_route_project(uuid)",
                "versioned_billing_route_source(uuid,uuid)",
            ):
                cursor.execute(
                    f"GRANT EXECUTE ON FUNCTION hookstride_data.{signature} "
                    "TO event_plan_router_fixture",
                )
            cursor.execute(
                """INSERT INTO hookstride_data.versioned_billing_router_runtime
                   (singleton,login_oid,target_id,runtime_manifest_digest,commissioning_until,
                    authority_until)
                   VALUES(true,%s::regrole::oid,%s,%s,clock_timestamp()+interval '1 hour',
                          clock_timestamp()-interval '1 second')""",
                (role,self.target,"b"*64),
            )
        cfg=connection.settings_dict
        ca=os.environ.get("HOOKSTRIDE_BILLING_ROUTER_TEST_CA")
        wrong_ca=os.environ.get("HOOKSTRIDE_BILLING_ROUTER_TEST_WRONG_CA")
        self.assertTrue(ca and Path(ca).is_file() and wrong_ca and Path(wrong_ca).is_file())
        def billing_dsn(user,password):
            query=urlencode({"sslmode":"verify-full","sslrootcert":ca})
            return (
                f"postgresql://{quote(user,safe='')}:{quote(password,safe='')}"
                f"@{cfg['HOST']}:{cfg['PORT']}/{quote(cfg['NAME'],safe='')}?{query}"
            )

        dsn=billing_dsn(role,password)
        # Physical connection evidence is recorded only on a real authenticated
        # restricted TLS session, never by owner configuration or a fake heartbeat.
        def observation_matrix(requested_target=self.target, manifest="b"*64):
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT * FROM hookstride_data."
                    "versioned_billing_connection_observations(%s,%s)",
                    (requested_target,manifest),
                )
                return dict(cursor.fetchall())
        matrix=observation_matrix()
        self.assertEqual(len(matrix),17)
        self.assertFalse(any(matrix.values()))
        with (
            self.assertRaises(DatabaseError),transaction.atomic(),connection.cursor() as cursor,
        ):
            cursor.execute(
                """INSERT INTO hookstride_data.versioned_billing_service_observation
                   SELECT 'base','billing_base_fixture'::regrole::oid,%s,%s,
                          clock_timestamp(),clock_timestamp()+interval '1 minute'""",
                (self.target,"b"*64),
            )
        base_dsn=billing_dsn("billing_base_fixture","synthetic-billing-base")
        with connect(base_dsn,autocommit=True) as base:
            base.execute("BEGIN READ ONLY")
            # Existing physical identity locks its pin, so a read-only
            # transaction cannot manufacture a durable service observation.
            with self.assertRaises(Error):
                base.execute(
                    "SELECT * FROM hookstride_data.versioned_billing_connection_identity()",
                )
            base.execute("ROLLBACK")
            self.assertFalse(observation_matrix()["base"])
            base.execute("SELECT * FROM hookstride_data.versioned_billing_connection_identity()")
            self.assertTrue(observation_matrix()["base"])
            with self.assertRaises(Error):
                base.execute("SELECT * FROM hookstride_data.versioned_billing_service_observation")
        with connect(dsn,autocommit=True) as router:
            router.execute("SELECT * FROM hookstride_data.versioned_billing_connection_identity()")
            matrix=observation_matrix()
            self.assertEqual(
                {kind for kind,observed in matrix.items() if observed},{"base","router"},
            )
            self.assertFalse(any(observation_matrix(uuid4()).values()))
            self.assertFalse(any(observation_matrix(manifest="c"*64).values()))
            with connection.cursor() as cursor:
                cursor.execute("UPDATE hookstride_data.versioned_billing_router_runtime "
                               "SET commissioning_until=clock_timestamp()+interval '1 second'")
            self.assertFalse(observation_matrix()["router"])
            with connection.cursor() as cursor:
                cursor.execute("UPDATE hookstride_data.versioned_billing_router_runtime "
                               "SET commissioning_until=clock_timestamp()+interval '1 hour'")
            router.execute(
                "SELECT hookstride_data.versioned_billing_router_heartbeat(%s,%s)",
                (self.target,"b"*64),
            )
            self.assertEqual(router.execute(
                "SELECT hookstride_data.versioned_billing_route_key(%s)",(digest_key,),
            ).fetchone(),("legacy",))
            # Connection observation alone did not authorize a runtime.
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT * FROM hookstride_data.versioned_billing_operational_status(%s,%s)",
                    (self.target,"b"*64),
                )
                status=dict(cursor.fetchall())
                self.assertEqual(len(status),18)
                self.assertEqual(
                    {component for component,ready in status.items() if ready},{"base","router"},
                )
                cursor.execute(
                    "SELECT hookstride_data.versioned_billing_workspace_source_compatible(%s)",
                    (self.project.account_id,),
                )
                self.assertEqual(cursor.fetchone(),(True,))
            from apps.billing.operational_readiness import operational_evidence

            evidence=operational_evidence(self.project.account_id,self.target,"b"*64)
            self.assertEqual(evidence.ready_components,{"base","router"})
            self.assertTrue(evidence.source_compatible)
            self.assertFalse(evidence.role_and_source_ready)
            with self.assertRaises(Error):
                router.execute(
                    "SELECT * FROM hookstride_data.versioned_billing_operational_status(%s,%s)",
                    (self.target,"b"*64),
                )
            with override_settings(
                WEBHOOK_INGRESS_ENCRYPTION_KEY=base64.urlsafe_b64encode(b"s"*32).decode(),
            ):
                source=IncomingSource.objects.create(
                    project=self.project,name="Unsupported legacy source",provider="mailgun",
                    signing_secret="synthetic-unmet-provider-proof",go_managed=True,
                )
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT hookstride_data.versioned_billing_workspace_source_compatible(%s)",
                    (self.project.account_id,),
                )
                self.assertEqual(cursor.fetchone(),(False,))
            self.assertFalse(operational_evidence(
                self.project.account_id,self.target,"b"*64,
            ).source_compatible)
            source.delete()

            self._activate_free()
            with connection.cursor() as cursor:
                cursor.execute(
                    "CREATE ROLE event_plan_scope_fixture LOGIN NOINHERIT "
                    "PASSWORD 'synthetic-event-plan-scope'",
                )
                cursor.execute("GRANT USAGE ON SCHEMA hookstride_data TO event_plan_scope_fixture")
                for signature in (
                    "refresh_event_plan_lot_scope(uuid,uuid,uuid)",
                    "versioned_billing_role_heartbeat(text,uuid,text)",
                    "versioned_billing_connection_identity()",
                ):
                    cursor.execute(f"GRANT EXECUTE ON FUNCTION hookstride_data.{signature} "
                                   "TO event_plan_scope_fixture")
                cursor.execute(
                    """INSERT INTO hookstride_data.versioned_billing_role_commission
                       (kind,login_oid,target_id,runtime_manifest_digest,commissioning_until)
                       VALUES('event_scope','event_plan_scope_fixture'::regrole::oid,%s,%s,
                              clock_timestamp()+interval '1 hour')""",(self.target,"b"*64),
                )
                cursor.execute(
                    """INSERT INTO hookstride_data.event_plan_scope_publisher_runtime
                       (singleton,login_oid,target_id,runtime_manifest_digest,authority_until)
                       VALUES(true,'event_plan_scope_fixture'::regrole::oid,%s,%s,
                              clock_timestamp()-interval '1 second')""",(self.target,"b"*64),
                )
            manifest,identity=_owner_pin(self.target)
            with connect(billing_dsn("event_plan_scope_fixture","synthetic-event-plan-scope"),
                         autocommit=True) as scope:
                self.assertTrue(refresh_workspace_scope(
                    self.project.account_id,self.target,(manifest,identity,{"event_scope":scope}),
                ))
                # A physically mismatched source pin is never accepted as a
                # successful scope cycle, even with actual valid restricted TLS.
                with self.assertRaises(GoEscrowConflict):
                    refresh_workspace_scope(
                        self.project.account_id,self.target,
                        (manifest,(*identity[:-1],uuid4()),{"event_scope":scope}),
                    )
            self.assertEqual(router.execute(
                "SELECT hookstride_data.versioned_billing_route_key(%s)",(digest_key,),
            ).fetchone(),("versioned",))
            runner=os.environ.get("HOOKSTRIDE_VERSIONED_OUTBOUND_TEST_BINARY")
            self.assertTrue(runner and Path(runner).is_file())
            with connection.cursor() as cursor:
                cursor.execute(
                    "CREATE ROLE event_plan_outbound_fixture LOGIN NOINHERIT "
                    "PASSWORD 'synthetic-event-plan-outbound'",
                )
                cursor.execute(
                    "GRANT USAGE ON SCHEMA hookstride_data TO event_plan_outbound_fixture",
                )
                cursor.execute(
                    "GRANT EXECUTE ON FUNCTION hookstride_data.event_plan_accept_outbound"
                    "(bytea,text,text,text,jsonb,uuid,boolean) TO event_plan_outbound_fixture",
                )
                cursor.execute(
                    "GRANT EXECUTE ON FUNCTION hookstride_data.versioned_billing_role_heartbeat"
                    "(text,uuid,text) TO event_plan_outbound_fixture",
                )
                cursor.execute(
                    "GRANT EXECUTE ON FUNCTION hookstride_data."
                    "versioned_billing_connection_identity() "
                    "TO event_plan_outbound_fixture",
                )
                cursor.execute(
                    """INSERT INTO hookstride_data.versioned_billing_role_commission
                       (kind,login_oid,target_id,runtime_manifest_digest,commissioning_until)
                       VALUES('outbound','event_plan_outbound_fixture'::regrole::oid,%s,%s,
                              clock_timestamp()+interval '1 hour')""",
                    (self.target,"b"*64),
                )
                cursor.execute(
                    """INSERT INTO hookstride_data.event_plan_outbound_runtime
                       (singleton,login_oid,target_id,runtime_manifest_digest,authority_until)
                       VALUES(true,'event_plan_outbound_fixture'::regrole::oid,%s,%s,
                              clock_timestamp()-interval '1 second')""",
                    (self.target,"b"*64),
                )
            with connection.cursor() as cursor:
                cursor.execute(
                    "CREATE ROLE event_plan_inbound_fixture LOGIN NOINHERIT "
                    "PASSWORD 'synthetic-event-plan-inbound'",
                )
                cursor.execute(
                    "GRANT USAGE ON SCHEMA hookstride_data TO event_plan_inbound_fixture",
                )
                for signature in (
                    "event_plan_inbound_snapshot(uuid,uuid)",
                    "event_plan_accept_inbound(uuid,uuid,uuid,bytea,text,text,text,text[])",
                    "versioned_billing_role_heartbeat(text,uuid,text)",
                    "versioned_billing_connection_identity()",
                ):
                    cursor.execute(
                        f"GRANT EXECUTE ON FUNCTION hookstride_data.{signature} "
                        "TO event_plan_inbound_fixture",
                    )
                cursor.execute(
                    """INSERT INTO hookstride_data.event_plan_inbound_runtime
                       (singleton,login_oid,target_id,runtime_manifest_digest,authority_until)
                       VALUES(true,'event_plan_inbound_fixture'::regrole::oid,%s,%s,
                              clock_timestamp()-interval '1 second')""",
                    (self.target,"b"*64),
                )
                cursor.execute(
                    """INSERT INTO hookstride_data.versioned_billing_role_commission
                       (kind,login_oid,target_id,runtime_manifest_digest,commissioning_until)
                       VALUES('inbound','event_plan_inbound_fixture'::regrole::oid,%s,%s,
                              clock_timestamp()+interval '1 hour')""",
                    (self.target,"b"*64),
                )
            inbound_dsn=billing_dsn("event_plan_inbound_fixture","synthetic-event-plan-inbound")
            base_dsn=billing_dsn("billing_base_fixture","synthetic-billing-base")
            outbound_dsn=billing_dsn("event_plan_outbound_fixture","synthetic-event-plan-outbound")
            actual=subprocess.run(
                [runner,"-test.run","^TestMixedBillingRouterRestrictedHTTPS$","-test.v"],
                timeout=35,check=False,capture_output=True,text=True,
                env={"PATH":os.defpath,"RUNNER_ENVIRONMENT":"github-hosted",
                     "HOOKSTRIDE_BILLING_ROUTER_TEST_DSN":dsn,
                     "HOOKSTRIDE_BILLING_ROUTER_OUTBOUND_DSN":outbound_dsn,
                     "HOOKSTRIDE_BILLING_ROUTER_INBOUND_DSN":inbound_dsn,
                     "HOOKSTRIDE_BILLING_ROUTER_BASE_DSN":base_dsn,
                     "HOOKSTRIDE_BILLING_ROUTER_TEST_DESTINATION":str(destination.pk),
                     "HOOKSTRIDE_BILLING_ROUTER_TEST_TARGET":str(self.target),
                     "HOOKSTRIDE_BILLING_ROUTER_TEST_CA":ca,
                     "HOOKSTRIDE_BILLING_ROUTER_TEST_WRONG_CA":wrong_ca},
            )
            self.assertEqual(actual.returncode,0,actual.stdout[-4000:]+actual.stderr[-1000:])
            self.assertIn("--- PASS: TestMixedBillingRouterRestrictedHTTPS",actual.stdout)
            # A normal short target lease deliberately differs from the
            # original one-hour scoped key expiry.
            with connection.cursor() as cursor:
                cursor.execute(
                    "UPDATE hookstride_data.api_keys SET expires_at=clock_timestamp()+"
                    "interval '90 seconds' WHERE digest=%s",(scoped_digest,),
                )
            self.assertEqual(router.execute(
                "SELECT hookstride_data.versioned_billing_route_key(%s)",(scoped_digest,),
            ).fetchone(),("versioned",))
            for offset in (-1,180):
                with connection.cursor() as cursor:
                    cursor.execute(
                        """UPDATE hookstride_data.api_keys
                           SET expires_at=clock_timestamp()+make_interval(secs=>%s)
                           WHERE digest=%s""",(offset,scoped_digest),
                    )
                with self.assertRaises(Error) as invalid_lease:
                    router.execute(
                        "SELECT hookstride_data.versioned_billing_route_key(%s)",(scoped_digest,),
                    )
                self.assertEqual(invalid_lease.exception.sqlstate,"HS401")
            with connection.cursor() as cursor:
                cursor.execute(
                    "UPDATE hookstride_data.api_keys SET expires_at=clock_timestamp()+"
                    "interval '90 seconds' WHERE digest=%s",(scoped_digest,),
                )
            APIKey.objects.filter(pk=scoped_key.pk).update(
                expires_at=timezone.now()-timedelta(seconds=1),
            )
            with self.assertRaises(Error) as expired_source:
                router.execute(
                    "SELECT hookstride_data.versioned_billing_route_key(%s)",(scoped_digest,),
                )
            self.assertEqual(expired_source.exception.sqlstate,"HS401")
            APIKey.objects.filter(pk=scoped_key.pk).update(expires_at=scoped_key.expires_at)
            # Revoking only the authoritative source row must immediately fence
            # the still-fresh target projection; no unscoped downgrade.
            scoped_key.revoke()
            with self.assertRaises(Error) as revoked:
                router.execute(
                    "SELECT hookstride_data.versioned_billing_route_key(%s)",(scoped_digest,),
                )
            self.assertEqual(revoked.exception.sqlstate,"HS401")
            with connect(outbound_dsn,autocommit=True) as outbound:
                outbound.execute(
                    "SELECT hookstride_data.versioned_billing_role_heartbeat(%s,%s,%s)",
                    ("outbound",self.target,"b"*64),
                )
                with self.assertRaises(Error) as revoked_writer:
                    outbound.execute(
                        """SELECT * FROM hookstride_data.event_plan_accept_outbound(
                           %s,'invalid','',NULL,NULL,NULL,false)""",(scoped_digest,),
                    )
                self.assertEqual(revoked_writer.exception.sqlstate,"HS401")
            # Actual source row lock contention cannot fall back to a cached
            # target credential even while both target leases remain valid.
            with transaction.atomic(),connection.cursor() as cursor:
                cursor.execute("SELECT id FROM webhooks_apikey WHERE id=%s FOR UPDATE",
                               (legacy_key.pk,))
                with self.assertRaises(Error) as busy_source:
                    router.execute(
                        "SELECT hookstride_data.versioned_billing_route_key(%s)",(digest_key,),
                    )
                self.assertEqual(busy_source.exception.sqlstate,"HSB02")
            for grant,revoke in (
                (
                    "GRANT SELECT ON hookstride_data.versioned_billing_connection_pin "
                    "TO billing_base_fixture",
                    "REVOKE SELECT ON hookstride_data.versioned_billing_connection_pin "
                    "FROM billing_base_fixture",
                ),
                (
                    "GRANT pg_read_all_data TO billing_base_fixture",
                    "REVOKE pg_read_all_data FROM billing_base_fixture",
                ),
                (
                    "GRANT EXECUTE ON FUNCTION hookstride_data."
                    "versioned_billing_connection_identity() TO billing_base_fixture "
                    "WITH GRANT OPTION",
                    "REVOKE GRANT OPTION FOR EXECUTE ON FUNCTION hookstride_data."
                    "versioned_billing_connection_identity() FROM billing_base_fixture",
                ),
            ):
                with connection.cursor() as cursor:
                    cursor.execute(grant)
                try:
                    with self.assertRaises(Error) as forbidden_pin:
                        router.execute(
                            "SELECT hookstride_data.versioned_billing_route_key(%s)",(digest_key,),
                        )
                    self.assertEqual(forbidden_pin.exception.sqlstate,"HSB02")
                finally:
                    with connection.cursor() as cursor:
                        cursor.execute(revoke)
            with connection.cursor() as cursor:
                cursor.execute(
                    "UPDATE hookstride_data.versioned_billing_connection_pin "
                    "SET system_identifier_sha256=%s",("f"*64,),
                )
            try:
                with self.assertRaises(Error) as physical:
                    router.execute(
                        "SELECT hookstride_data.versioned_billing_route_key(%s)",(digest_key,),
                    )
                self.assertEqual(physical.exception.sqlstate,"HSB02")
            finally:
                with connection.cursor() as cursor:
                    cursor.execute(
                        """UPDATE hookstride_data.versioned_billing_connection_pin
                           SET system_identifier_sha256=(SELECT encode(
                               sha256(convert_to(c.system_identifier::text,'UTF8')),'hex')
                               FROM pg_control_system() c)""",
                    )
            with self.assertRaises(Error):
                router.execute("SELECT * FROM hookstride_data.events")
            with (
                self.assertRaisesMessage(DatabaseError,"current funding or hold witness"),
                transaction.atomic(),
                connection.cursor() as cursor,
            ):
                cursor.execute(
                    """INSERT INTO hookstride_data.events(id,project_id,destination_id,
                       event_type,payload) VALUES(%s,%s,%s,'fixture.unfunded','{}')""",
                    (uuid4(),self.project.pk,destination.pk),
                )
            foreign_owner=verified_user(
                email=f"router-foreign-{uuid4()}@example.invalid",workspace_name="Other router",
            )
            foreign_project=create_test_project(foreign_owner)
            sibling=Project.objects.create(
                account_id=self.project.account_id,name="Router scope mismatch",
                slug="router-mismapped-synthetic",environment=Project.Environment.PRODUCTION,
            )
            sibling_destination=uuid4()
            sibling_source=uuid4()
            with connection.cursor() as cursor:
                cursor.execute(
                    "INSERT INTO hookstride_data.projects(id,config_expires_at) "
                    "VALUES(%s,clock_timestamp()+interval '1 hour')",(sibling.pk,),
                )
                cursor.execute(
                    "INSERT INTO hookstride_data.workspace_intake_projects VALUES(%s,%s)",
                    (sibling.pk,foreign_project.account_id),
                )
                cursor.execute(
                    "INSERT INTO hookstride_data.destinations(project_id,id) VALUES(%s,%s)",
                    (sibling.pk,sibling_destination),
                )
            for query,args in (
                (
                    """INSERT INTO hookstride_data.events(id,project_id,destination_id,
                       event_type,payload) VALUES(%s,%s,%s,'fixture.scope','{}')""",
                    (uuid4(),sibling.pk,sibling_destination),
                ),
                (
                    """INSERT INTO hookstride_data.inbound_receipts
                       (project_id,source_id,external_id,fingerprint,routed)
                       VALUES(%s,%s,'mismapped-zero',%s,0)""",
                    (sibling.pk,sibling_source,digest_key),
                ),
            ):
                with (
                    self.assertRaisesMessage(DatabaseError,"billing workspace scope differs"),
                    transaction.atomic(),
                    connection.cursor() as cursor,
                ):
                    cursor.execute(query,args)
            with connection.cursor() as cursor:
                cursor.execute("SELECT count(*) FROM hookstride_data.inbound_receipts")
                self.assertEqual(cursor.fetchone()[0],0)
            with connection.cursor() as cursor:
                cursor.execute("SELECT count(*) FROM hookstride_data.events")
                self.assertEqual(cursor.fetchone()[0],1)
                cursor.execute("SELECT sum(consumed) FROM hookstride_data.event_plan_meter_lots")
                self.assertEqual(cursor.fetchone()[0],2)
                cursor.execute("CREATE SCHEMA billing_router_drift_fixture")
                cursor.execute("CREATE TABLE billing_router_drift_fixture.data(value integer)")
                cursor.execute(
                    "GRANT SELECT(value) ON billing_router_drift_fixture.data "
                    "TO event_plan_router_fixture",
                )
            try:
                with self.assertRaises(Error):
                    router.execute(
                        "SELECT hookstride_data.versioned_billing_route_key(%s)",(digest_key,),
                    )
            finally:
                with connection.cursor() as cursor:
                    cursor.execute("DROP SCHEMA billing_router_drift_fixture CASCADE")
            with connection.cursor() as cursor:
                cursor.execute(
                    "UPDATE hookstride_data.api_keys SET revoked_at=clock_timestamp() "
                    "WHERE digest=%s",(digest_key,),
                )
            with self.assertRaises(Error):
                router.execute(
                    "SELECT hookstride_data.versioned_billing_route_key(%s)",(digest_key,),
                )

    def _drop_router_fixture_role(self):
        with connection.cursor() as cursor:
            for role in ("event_plan_router_fixture","event_plan_outbound_fixture",
                         "event_plan_inbound_fixture","billing_base_fixture",
                         "event_plan_scope_fixture","billing_hold_base_fixture",
                         "event_plan_normal_hold_fixture"):
                cursor.execute("SELECT EXISTS(SELECT FROM pg_roles WHERE rolname=%s)",(role,))
                if cursor.fetchone()[0]:
                    cursor.execute(f"DROP OWNED BY {role}")
                    cursor.execute(f"DROP ROLE {role}")

    def test_identity_system_digest_non_super_owner_narrow_privilege(self):
        # Actual disposable pg_control_system permission: a non-super schema
        # owner receives only this exact built-in EXECUTE, never pg_monitor.
        with transaction.atomic(),connection.cursor() as cursor:
            cursor.execute("CREATE ROLE billing_identity_owner_probe NOLOGIN NOINHERIT")
            cursor.execute(
                "CREATE SCHEMA billing_identity_owner_probe "
                "AUTHORIZATION billing_identity_owner_probe",
            )
            cursor.execute("REVOKE EXECUTE ON FUNCTION pg_catalog.pg_control_system() FROM PUBLIC")
            cursor.execute(
                """CREATE FUNCTION billing_identity_owner_probe.system_digest()
                   RETURNS text LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog
                   AS $fixture$
                   DECLARE digest text;
                   BEGIN
                      SELECT encode(sha256(convert_to(c.system_identifier::text,'UTF8')),'hex')
                      INTO digest FROM pg_control_system() c;
                      RETURN digest;
                   END;
                   $fixture$""",
            )
            cursor.execute(
                "ALTER FUNCTION billing_identity_owner_probe.system_digest() "
                "OWNER TO billing_identity_owner_probe",
            )
            cursor.execute(
                "REVOKE ALL ON FUNCTION billing_identity_owner_probe.system_digest() FROM PUBLIC",
            )
            with self.assertRaises(DatabaseError),transaction.atomic():
                cursor.execute("SELECT billing_identity_owner_probe.system_digest()")
            cursor.execute(
                "GRANT EXECUTE ON FUNCTION pg_catalog.pg_control_system() "
                "TO billing_identity_owner_probe",
            )
            cursor.execute("SELECT billing_identity_owner_probe.system_digest()")
            self.assertRegex(cursor.fetchone()[0],r"^[a-f0-9]{64}$")
            cursor.execute(
                "SELECT pg_has_role('billing_identity_owner_probe','pg_monitor','MEMBER')",
            )
            self.assertEqual(cursor.fetchone(),(False,))
            transaction.set_rollback(True)

    def test_router_pristine_install_refuses_sealed_history_without_current_roster(self):
        purchase=self.make_purchase()
        with transaction.atomic():
            self.stamp_fixture_activation(purchase)
            lot=self.publish_fixture_lot(purchase)
        with transaction.atomic():
            revoke_event_plan_purchase(purchase.record)
        self.assertEqual(self._reconcile_lot(lot),"revoked")
        with connection.cursor() as cursor:
            # Synthetic historical-only fixture, never a data migration:
            # simulate a prior schema with no retained current roster.
            cursor.execute("TRUNCATE hookstride_data.event_plan_meter_current_projects")
            cursor.execute("SELECT count(*) FROM hookstride_data.event_plan_meter_current_projects")
            self.assertEqual(cursor.fetchone()[0],0)
            cursor.execute(
                "SELECT sealed_at IS NOT NULL FROM hookstride_data.event_plan_meter_lots "
                "WHERE lot_id=%s",(lot,),
            )
            self.assertEqual(cursor.fetchone(),(True,))
        with (
            self.assertRaisesMessage(DatabaseError,"requires pristine authority"),
            connection.cursor() as cursor,
        ):
            cursor.execute((ROOT/"dataplane/versioned_billing_router.sql").read_text())
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT count(*) FROM pg_attribute WHERE attrelid="
                "'hookstride_data.projects'::regclass AND attname='versioned_billing_target_id'",
            )
            self.assertEqual(cursor.fetchone()[0],0)

    def _assert_managed_provider_billing(self,provider):
        period=self._activate_free()
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT lot_id FROM hookstride_data.event_plan_meter_lots WHERE free_period_id=%s",
                (period.pk,),
            )
            lot_id=cursor.fetchone()[0]
        self._run_restricted_inbound(f"provider-{provider}",lot_id)
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT count(*),sum(units) FROM hookstride_data.event_plan_meter_receipts "
                "WHERE workspace_id=%s AND kind='inbound'",(self.project.account_id,),
            )
            self.assertEqual(cursor.fetchone(),(2,3))
            cursor.execute(
                "SELECT count(*) FROM hookstride_data.event_plan_funded_retention "
                "WHERE workspace_id=%s",(self.project.account_id,),
            )
            expected=4 if provider in {"shopify","gitbucket","github"} else 2
            self.assertEqual(cursor.fetchone()[0],expected)
            cursor.execute("SELECT count(*) FROM hookstride_data.monthly_usage")
            self.assertEqual(cursor.fetchone()[0],0)

    def test_versioned_checkout_provider_actual_signed_https(self):
        self._assert_managed_provider_billing("checkout")

    def test_versioned_sumsub_provider_actual_signed_https(self):
        self._assert_managed_provider_billing("sumsub")

    def test_versioned_standard_webhooks_actual_signed_https(self):
        self._assert_managed_provider_billing("standard_webhooks")

    def test_versioned_shopify_provider_actual_signed_https(self):
        self._assert_managed_provider_billing("shopify")

    def test_versioned_gitbucket_exact_preview_actual_signed_https(self):
        self._assert_managed_provider_billing("gitbucket")

    def test_versioned_github_provider_actual_signed_https(self):
        self._assert_managed_provider_billing("github")

    def test_versioned_paystack_provider_actual_signed_https(self):
        self._assert_managed_provider_billing("paystack")

    def test_versioned_stripe_provider_actual_signed_https(self):
        self._assert_managed_provider_billing("stripe")

    def test_versioned_monnify_provider_actual_signed_https(self):
        self._assert_managed_provider_billing("monnify")

    def test_versioned_lemon_squeezy_provider_actual_signed_https(self):
        self._assert_managed_provider_billing("lemon_squeezy")

    def test_versioned_resend_provider_actual_signed_https(self):
        self._assert_managed_provider_billing("resend")

    def test_versioned_trusted_reference_actual_scope_retirement_https(self):
        period=self._activate_free()
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT lot_id FROM hookstride_data.event_plan_meter_lots WHERE free_period_id=%s",
                (period.pk,),
            )
            lot_id=cursor.fetchone()[0]
        self._run_restricted_inbound("reference",lot_id)
        self.assertEqual(self.consumed(lot_id),4)
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT count(*),sum(units) FROM hookstride_data.event_plan_meter_receipts "
                "WHERE kind='inbound'",
            )
            self.assertEqual(cursor.fetchone(),(3,4))
            cursor.execute(
                "SELECT count(*) FROM hookstride_data.events",
            )
            self.assertEqual(cursor.fetchone(),(1,))

    def test_versioned_gocardless_batch_atomic_signed_https(self):
        self._assert_managed_provider_billing("gocardless")

    def test_versioned_hubspot_batch_canonical_retry_signed_https(self):
        self._assert_managed_provider_billing("hubspot")

    def test_versioned_paid_advanced_typed_routing_actual_signed_https(self):
        purchase=self.make_purchase()
        with patch("apps.billing.event_plan_runtime.activation_runtime_ready",return_value=True):
            purchase=activate_paid_event_plan(
                workspace_id=self.project.account_id,purchase_id=purchase.pk,target_id=self.target,
            )
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT lot_id FROM hookstride_data.event_plan_meter_lots WHERE purchase_id=%s",
                (purchase.pk,),
            )
            lot_id=cursor.fetchone()[0]
        self._run_restricted_inbound("advanced",lot_id)
        self.assertEqual(self.consumed(lot_id),4)
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT count(*),sum(units) FROM hookstride_data.event_plan_meter_receipts "
                "WHERE kind='inbound'",
            )
            self.assertEqual(cursor.fetchone(),(3,4))
            cursor.execute(
                "SELECT count(*),count(DISTINCT destination_id) FROM hookstride_data.events",
            )
            self.assertEqual(cursor.fetchone(),(2,2))
            with self.assertRaises(DatabaseError) as no_paid, transaction.atomic():
                cursor.execute(
                    "SELECT hookstride_data.versioned_inbound_route_matches("
                    "r,'{\"n\":1,\"nullable\":null}'::jsonb,'fixture.fanout',false) "
                    "FROM public.ingress_eventroute r WHERE r.conditions<>'{}'::jsonb",
                )
            self.assertEqual(no_paid.exception.__cause__.sqlstate,"HSB02")

    def test_versioned_full_body_provider_identity_exact_roster(self):
        import json

        self._activate_free()
        # The real normal installer and existing inbound fixture also run this
        # exact SQL; verify every eligible registry path independently in PG.
        with connection.cursor() as cursor:
            cursor.execute((ROOT/"dataplane/versioned_outbound_acceptance_witness.sql").read_text())
            for filename in (
                "polling_control_authority.sql","polling_runtime_authority.sql",
                "polling_role_readiness.sql","polling_lease_schema.sql","polling_leases.sql",
                "polling_projection.sql","event_plan_polling.sql","event_plan_holds.sql",
                "event_plan_outbound_acceptance.sql","event_plan_funded_retention.sql",
                "event_plan_inbound_acceptance.sql",
            ):
                cursor.execute((ROOT/"dataplane"/filename).read_text())
            roster = (
            ("adyen", ""),
            ("airtable", ""),
            ("alchemy", "type"),
            ("asana", ""),
            ("attio", ""),
            ("bigcommerce", "scope"),
            ("bitbucket", ""),
            ("buildkite", "event"),
            ("cal_com", "triggerEvent"),
            ("calendly", "event"),
            ("checkout", "type"),
            ("circleci", "type"),
            ("clerk", "type"),
            ("clickup", "event"),
            ("cloudinary", "notification_type"),
            ("coinbase_commerce", "event.type"),
            ("custom", ""),
            ("customer_io", "event_type"),
            ("discord", ""),
            ("docusign", "event"),
            ("dodo_payments", "type"),
            ("dropbox", ""),
            ("elevenlabs", "type"),
            ("front", ""),
            ("gitbucket", ""),
            ("gitea", ""),
            ("github", ""),
            ("grafana", "status"),
            ("helpscout", ""),
            ("heroku", "resource"),
            ("intercom", "topic"),
            ("jira", "webhookEvent"),
            ("klaviyo", ""),
            ("launchdarkly", ""),
            ("lemon_squeezy", "meta.event_name"),
            ("linear", "type"),
            ("loops", "eventName"),
            ("mailchimp", "type"),
            ("medusa_cloud", "type"),
            ("meta_graph", ""),
            ("mollie", "type"),
            ("mongodb_atlas", ""),
            ("monnify", "eventType"),
            ("mux", "type"),
            ("netlify", ""),
            ("notion", "type"),
            ("openai", "type"),
            ("paddle", "event_type"),
            ("pagerduty", "event.event_type"),
            ("paystack", "event"),
            ("persona", ""),
            ("plain", ""),
            ("polar", "type"),
            ("razorpay", "event"),
            ("recurly", "event_type"),
            ("render", "type"),
            ("replicate", "status"),
            ("resend", "type"),
            ("sanity", ""),
            ("sendgrid", ""),
            ("sentry", ""),
            ("shopify", ""),
            ("slack", ""),
            ("square", "type"),
            ("standard_webhooks", ""),
            ("stripe", "type"),
            ("sumsub", "type"),
            ("supabase", "type"),
            ("tailscale", ""),
            ("telnyx", "data.event_type"),
            ("trello", "action.type"),
            ("typeform", "event_type"),
            ("vercel", "type"),
            ("webflow", "triggerType"),
            ("whatsapp", ""),
            ("woocommerce", ""),
            ("workos", "event"),
            ("zendesk", "type"),
            ("zoom", "event"),
            )
            for provider, path in roster:
                body = {"id": "body-id", "type": "generic-type"}
                if path:
                    fields = path.split(".")
                    obj = body
                    for field in fields[:-1]:
                        obj = obj.setdefault(field, {})
                    obj[fields[-1]] = "fixture.signed"
                original = json.dumps(body, separators=(",", ":"))
                raw_digest = hashlib.sha256(original.encode()).digest()
                signed_header = "header-id"
                if provider in {"github","gitbucket","shopify"}:
                    expected = (raw_digest.hex(), f"{provider}.event")
                elif provider == "paystack":
                    expected = (raw_digest.hex(), "fixture.signed")
                elif provider == "standard_webhooks":
                    expected = (signed_header, "generic-type")
                else:
                    expected = ("body-id", "fixture.signed" if path else "generic-type")
                cursor.execute(
                    "SELECT * FROM hookstride_data.versioned_full_body_inbound_identity("
                    "%s,%s::jsonb,%s,%s)", (provider, original, raw_digest, signed_header),
                )
                self.assertEqual(cursor.fetchone(), expected, provider)
            canonical = (
                r'{"a":{"x":2},"b":"back\\slash","z":[1.00e+2,'
                r'"\u003c\u003e\u0026\u2028",null]}'
            )
            raw = (
                r'{"z":[1.00e+2,"<>&\u2028",null],"a":{"x":1,"x":2},'
                r'"\u0062":"back\\slash"}'
            )
            cursor.execute(
                "SELECT hookstride_data.versioned_go_canonical_json(%s::json,0)",(raw,),
            )
            self.assertEqual(cursor.fetchone(),(canonical,))
            predicates = (
                ({"mode":"all","rules":[{"path":"a.b","op":"exists"}]},'{"a":{"b":null}}',True),
                ({"mode":"all","rules":[{"path":"a.b","op":"exists"}]},'{"a":{}}',False),
                ({"mode":"all","rules":[{"path":"n","op":"eq","value":1}]},'{"n":true}',False),
                ({"mode":"all","rules":[{"path":"n","op":"eq","value":1}]},'{"n":1.0}',True),
                ({"mode":"any","rules":[{"path":"a","op":"exists"},
                    {"path":"b","op":"eq","value":None}]},'{"b":null}',True),
            )
            for conditions,body,expected in predicates:
                cursor.execute(
                    "SELECT hookstride_data.versioned_inbound_typed_conditions("
                    "%s::jsonb,%s::jsonb)",
                    (json.dumps(conditions),body),
                )
                self.assertEqual(cursor.fetchone(),(expected,))
            for provider in (
                "braintree","hubspot","gocardless","okta","twilio","mailgun","unknown",
            ):
                cursor.execute(
                    "SELECT hookstride_data.versioned_full_body_inbound_provider(%s)", (provider,),
                )
                self.assertEqual(cursor.fetchone(), (False,), provider)

    def test_versioned_hold_expiry_notices_typed_once_no_payment_or_payload(self):
        from apps.billing.models import VersionedCreditHoldExpiryNotice, VersionedHoldNoticeHealth
        from apps.billing.versioned_hold_notices import (
            current_recipient,
            dispatch_versioned_hold_notices,
            pin_recipient,
            transfer_versioned_hold_notices,
        )
        from apps.controlplane.models import AccountMembership

        self._activate_free()
        with connection.cursor() as cursor:
            cursor.execute((ROOT/"dataplane/versioned_outbound_acceptance_witness.sql").read_text())
            for filename in (
                "polling_control_authority.sql","polling_runtime_authority.sql",
                "polling_role_readiness.sql","polling_lease_schema.sql","polling_leases.sql",
                "polling_projection.sql","event_plan_polling.sql","event_plan_holds.sql",
                "event_plan_outbound_acceptance.sql","event_plan_funded_retention.sql",
                "event_plan_inbound_acceptance.sql",
                "event_plan_inbound_holds.sql","versioned_hold_expiry_notice.sql",
            ):
                cursor.execute((ROOT/"dataplane"/filename).read_text())
            cursor.execute(
                "CREATE ROLE versioned_notice_worker_fixture LOGIN NOINHERIT "
                "PASSWORD 'synthetic-versioned-notice-worker'",
            )
            cursor.execute(
                "GRANT USAGE ON SCHEMA hookstride_data TO versioned_notice_worker_fixture",
            )
            for signature in (
                "process_event_plan_hold(uuid,uuid,boolean)",
                "event_plan_hold_heartbeat(uuid,text)",
                "event_plan_due_holds(uuid,text,integer,boolean)",
                "event_plan_defer_hold(uuid,uuid)",
            ):
                cursor.execute(
                    f"GRANT EXECUTE ON FUNCTION hookstride_data.{signature} "
                    "TO versioned_notice_worker_fixture",
                )
            cursor.execute(
                """INSERT INTO hookstride_data.event_plan_hold_runtime
                   VALUES(true,%s,'versioned_notice_worker_fixture'::regrole::oid,%s,
                          clock_timestamp()-interval '1 second',
                          clock_timestamp()+interval '1 hour')""",
                (self.target,"b"*64),
            )
        self.addCleanup(self._drop_versioned_notice_worker)
        cfg=connection.settings_dict
        dsn=make_conninfo(
            host=cfg["HOST"],port=cfg["PORT"],dbname=cfg["NAME"],
            user="versioned_notice_worker_fixture",password="synthetic-versioned-notice-worker",
            sslmode="disable",
        )
        secret="synthetic-notice-no-provider-call"
        with (
            override_settings(RESEND_API_KEY=secret,AUTH_EMAIL_FROM="notice@example.invalid"),
            patch("apps.billing.versioned_hold_notices.httpx.post") as send,
            connect(dsn,autocommit=True) as worker,
        ):
            worker.execute(
                "SELECT hookstride_data.event_plan_hold_heartbeat(%s,%s)",(self.target,"b"*64),
            )
            self.assertEqual(dispatch_versioned_hold_notices(),0)
            self.assertTrue(VersionedHoldNoticeHealth.objects.filter(pk=1).exists())
            send.assert_not_called()
            workspace,tenant=self.project.account_id,self.project.pk
            hold,receipt,source=uuid4(),uuid4(),uuid4()
            raw=b'{"private":"synthetic"}'
            fingerprint=hashlib.sha256(raw).digest()
            accepted=timezone.now()-timedelta(hours=25)
            deadline=accepted+timedelta(days=1)
            finalized=timezone.now()-timedelta(minutes=10)
            with transaction.atomic(),connection.cursor() as cursor:
                # Complete synthetic historical zero-route inbound receipt;
                # its exact live worker counterpart is tested separately.
                # No source/target debit and no queued item for either state.
                cursor.execute(
                    """INSERT INTO hookstride_data.event_plan_holds
                       (id,workspace_id,project_id,target_id,runtime_manifest_digest,hold_kind,
                        inbound_receipt_id,inbound_source_id,inbound_raw_bytes,inbound_routed,
                        inbound_event_type,receipt_scope,receipt_key,fingerprint,items,
                        stored_bytes,accepted_at,expires_at)
                       VALUES(%s,%s,%s,%s,%s,'inbound',%s,%s,%s,0,'fixture.zero',
                              %s,'zero-notice',%s,1,1024,%s,%s)""",
                    (hold,workspace,tenant,self.target,"b"*64,receipt,source,len(raw),f"inbound:{source}",
                     fingerprint,accepted,deadline),
                )
                cursor.execute(
                    """INSERT INTO hookstride_data.inbound_receipts
                       (project_id,source_id,external_id,id,fingerprint,routed,accepted_at)
                       VALUES(%s,%s,'zero-notice',%s,%s,0,%s)""",
                    (tenant,source,receipt,fingerprint,accepted),
                )
                cursor.execute(
                    """UPDATE hookstride_data.inbound_receipts
                       SET versioned_hold_id=%s,credit_hold_status='held_for_credits',
                           credit_hold_expires_at=%s WHERE id=%s""",(hold,deadline,receipt),
                )
                cursor.execute(
                    "UPDATE hookstride_data.credit_hold_runtime "
                    "SET active_items=1,active_bytes=1024 WHERE singleton",
                )
                cursor.execute(
                    """UPDATE hookstride_data.event_plan_holds
                       SET state='expired',finalized_at=%s,transition_xid=pg_current_xact_id()
                       WHERE id=%s""",(finalized,hold),
                )
                cursor.execute(
                    "UPDATE hookstride_data.inbound_receipts SET credit_hold_status="
                    "'expired_for_credits' WHERE id=%s",(receipt,),
                )
                cursor.execute(
                    "UPDATE hookstride_data.credit_hold_runtime "
                    "SET active_items=0,active_bytes=0 WHERE singleton",
                )
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT expired_outbound_events,expired_inbound_notifications,"
                    "expired_routed_items,notified_at FROM hookstride_data."
                    "versioned_hold_expiry_notice "
                    "WHERE hold_id=%s",(hold,),
                )
                self.assertEqual(cursor.fetchone(),(0,1,0,None))
                cursor.execute("SELECT count(*) FROM hookstride_data.event_plan_meter_receipts")
                self.assertEqual(cursor.fetchone()[0],0)
            def seed_late(count,ready=None,release=None):
                # Sequential complete historical zero-route expiry witnesses
                # may exceed concurrent physical hold capacity in one bucket.
                # Never consume units or allocate a delivery position.
                with transaction.atomic(),connection.cursor() as cursor:
                    for _ in range(count):
                        next_hold,next_receipt=uuid4(),uuid4()
                        external=f"late-zero-{uuid4()}"
                        cursor.execute(
                            """INSERT INTO hookstride_data.event_plan_holds
                               (id,workspace_id,project_id,target_id,runtime_manifest_digest,hold_kind,
                                inbound_receipt_id,inbound_source_id,inbound_raw_bytes,inbound_routed,
                                inbound_event_type,receipt_scope,receipt_key,fingerprint,items,
                                stored_bytes,accepted_at,expires_at)
                               VALUES(%s,%s,%s,%s,%s,'inbound',%s,%s,%s,0,'fixture.zero',
                                      %s,%s,%s,1,1024,%s,%s)""",
                            (next_hold,workspace,tenant,self.target,"b"*64,next_receipt,source,
                             len(raw),f"inbound:{source}",external,fingerprint,accepted,deadline),
                        )
                        cursor.execute(
                            """INSERT INTO hookstride_data.inbound_receipts
                               (project_id,source_id,external_id,id,fingerprint,routed,accepted_at)
                               VALUES(%s,%s,%s,%s,%s,0,%s)""",
                            (tenant,source,external,next_receipt,fingerprint,accepted),
                        )
                        cursor.execute(
                            """UPDATE hookstride_data.inbound_receipts
                               SET versioned_hold_id=%s,credit_hold_status='held_for_credits',
                                   credit_hold_expires_at=%s WHERE id=%s""",
                            (next_hold,deadline,next_receipt),
                        )
                        cursor.execute(
                            "UPDATE hookstride_data.credit_hold_runtime "
                            "SET active_items=1,active_bytes=1024 WHERE singleton",
                        )
                        cursor.execute(
                            """UPDATE hookstride_data.event_plan_holds SET state='expired',
                               finalized_at=%s,transition_xid=pg_current_xact_id() WHERE id=%s""",
                            (finalized,next_hold),
                        )
                        cursor.execute(
                            "UPDATE hookstride_data.inbound_receipts SET credit_hold_status="
                            "'expired_for_credits' WHERE id=%s",(next_receipt,),
                        )
                        cursor.execute(
                            "UPDATE hookstride_data.credit_hold_runtime "
                            "SET active_items=0,active_bytes=0 WHERE singleton",
                        )
                    if ready is not None:
                        ready.set()
                        self.assertTrue(release.wait(20))
            ready,release=Event(),Event()
            def delayed():
                close_old_connections()
                try:
                    seed_late(1,ready,release)
                finally:
                    connections.close_all()
            with ThreadPoolExecutor(max_workers=1) as executor:
                future=executor.submit(delayed)
                try:
                    self.assertTrue(ready.wait(20))
                    transfer_versioned_hold_notices(self.target)
                    self.assertEqual(VersionedCreditHoldExpiryNotice.objects.count(),1)
                finally:
                    release.set()
                future.result(timeout=30)
            first_notice=VersionedCreditHoldExpiryNotice.objects.get(workspace_id=workspace)
            with (
                self.assertRaisesMessage(DatabaseError,"fresh source outbox absent"),
                transaction.atomic(),connection.cursor() as cursor,
            ):
                cursor.execute(
                    """UPDATE hookstride_data.versioned_hold_expiry_notice
                       SET notified_at=clock_timestamp(),batch_digest=%s,disposition='outbox'
                       WHERE notified_at IS NULL AND target_id=%s AND workspace_id=%s""",
                    (first_notice.batch_digest,self.target,workspace),
                )
            with (
                self.assertRaisesMessage(DatabaseError,"versioned notice outbox retained"),
                transaction.atomic(),
            ):
                first_notice.delete()
            self.assertEqual(dispatch_versioned_hold_notices(),2)
            self.assertEqual(dispatch_versioned_hold_notices(),0)
            payload=send.call_args.kwargs["json"]
            self.assertIn("0 outbound event(s) and 1 inbound notification(s)",payload["text"])
            self.assertIn("not delivered or charged",payload["text"])
            self.assertNotIn("private",payload["text"])
            self.assertEqual(payload["to"],[self.owner.email])
            notices=VersionedCreditHoldExpiryNotice.objects.filter(workspace_id=workspace)
            self.assertEqual(notices.count(),2)
            self.assertTrue(all(n.sent_at for n in notices))
            seed_late(1001)
            for _ in range(5):
                self.assertEqual(dispatch_versioned_hold_notices(),1)
            self.assertEqual(dispatch_versioned_hold_notices(),0)
            self.assertEqual(send.call_count,7)
            idempotency_keys={
                call.kwargs["headers"]["Idempotency-Key"] for call in send.call_args_list
            }
            self.assertEqual(len(idempotency_keys),7)
            notices=list(VersionedCreditHoldExpiryNotice.objects.filter(workspace_id=workspace))
            self.assertEqual(sum(row.receipt_count for row in notices),1003)
            self.assertEqual(sum(row.expired_inbound_notifications for row in notices),1003)
            self.assertTrue(all(row.receipt_count<=250 and row.sent_at for row in notices))
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT count(*) FROM hookstride_data.versioned_hold_expiry_notice "
                    "WHERE notified_at IS NOT NULL",
                )
                self.assertEqual(cursor.fetchone()[0],1003)
                cursor.execute("SELECT count(*) FROM hookstride_data.event_plan_meter_receipts")
                self.assertEqual(cursor.fetchone()[0],0)

            # Finally prove actual recipient transfer after the first pinned
            # claim. No retry may notify a different owner with old evidence.
            seed_late(1)
            transfer_versioned_hold_notices(self.target)
            pending=VersionedCreditHoldExpiryNotice.objects.get(sent_at__isnull=True)
            token=uuid4()
            VersionedCreditHoldExpiryNotice.objects.filter(pk=pending.pk).update(claim_token=token)
            recipient=pin_recipient(pending.pk,token)
            self.assertIsNotNone(recipient)
            replacement=verified_user(
                email=f"notice-owner-{uuid4()}@example.invalid",workspace_name="Notice new owner",
            )
            with transaction.atomic():
                AccountMembership.objects.filter(
                    account_id=workspace,user_id=self.owner.pk,
                ).update(is_active=False)
                AccountMembership.objects.create(
                    account_id=workspace,user=replacement,role=AccountMembership.Role.OWNER,
                    is_active=True,
                )
            self.assertIsNone(current_recipient(pending.pk,token,recipient))
            self.assertEqual(dispatch_versioned_hold_notices(),0)
            self.assertEqual(send.call_count,7)
            pending.refresh_from_db()
            self.assertIsNotNone(pending.abandoned_at)
            self.assertIsNone(pending.sent_at)

            VersionedHoldNoticeHealth.objects.all().delete()
            with (
                self.assertRaisesMessage(DatabaseError,"notification readiness unavailable"),
                transaction.atomic(),connection.cursor() as cursor,
            ):
                cursor.execute(
                    """INSERT INTO hookstride_data.event_plan_holds
                       (workspace_id,project_id,target_id,runtime_manifest_digest,receipt_scope,
                        receipt_key,fingerprint,items,stored_bytes,accepted_at,expires_at)
                       VALUES(%s,%s,%s,%s,'outbound','no-health',%s,1,1024,%s,%s)""",
                    (workspace,tenant,self.target,"b"*64,fingerprint,accepted,deadline),
                )

    def _drop_versioned_notice_worker(self):
        with connection.cursor() as cursor:
            cursor.execute("DROP OWNED BY versioned_notice_worker_fixture")
            cursor.execute("DROP ROLE versioned_notice_worker_fixture")

    def test_versioned_free_real_https_retention_and_duplicate(self):
        period=self._activate_free()
        self._run_restricted_outbound("retention-free")
        with connection.cursor() as cursor:
            cursor.execute(
                """SELECT l.consumed,f.retention_days,r.units,r.payload_bytes
                   FROM hookstride_data.event_plan_meter_lots l
                   JOIN hookstride_data.event_plan_funded_retention f
                     ON f.workspace_id=l.workspace_id
                   JOIN hookstride_data.event_plan_meter_receipts r ON r.receipt_id=f.event_id
                   WHERE l.free_period_id=%s""",
                (period.pk,),
            )
            self.assertEqual(cursor.fetchall(),[(2,7,2,65537)])
            cursor.execute("SELECT count(*) FROM hookstride_data.delivery_outbox")
            self.assertEqual(cursor.fetchone()[0],1)
            cursor.execute("SELECT count(*) FROM hookstride_data.monthly_usage")
            self.assertEqual(cursor.fetchone()[0],0)


    def test_versioned_team_retention_survives_project_downgrade_and_real_prune(self):
        purchase=self.make_purchase("team",250_000)
        with transaction.atomic():
            self.stamp_fixture_activation(purchase)
            lot=self.publish_fixture_lot(purchase)
        self._run_restricted_outbound("retention-team")
        self.assertEqual(self.consumed(lot),2)

    def test_versioned_balance_exact_workspace_and_policy(self):
        legacy = self.client.get(self.prefix+"versioned-balance/", secure=True)
        self.assertEqual(legacy.status_code,200)
        self.assertEqual(legacy.data["code"],"LEGACY_BILLING_AUTHORITY")
        self.assertIsNone(legacy.data["balances"])
        self._activate_free()
        self.assertEqual(self.debit(size=65537),("payload-64kib-v1",2,False))
        response=self.client.get(self.prefix+"versioned-balance/",secure=True)
        self.assertEqual(response.status_code,200,response.data)
        self.assertEqual((response.data["plan"],response.data["project_limit"]),("free",1))
        self.assertFalse(response.data["runtime_available"])
        row=response.data["balances"][0]
        self.assertEqual((row["kind"],row["policy"],row["allocated"],row["consumed"],
                          row["remaining"],row["rollover"]),
                         ("free","payload-64kib-v1",50000,2,49998,False))
        other=verified_user(
            email=f"foreign-balance-{uuid4()}@example.invalid",workspace_name="Foreign balance",
        )
        other_project=create_test_project(other)
        result=self.client.get(
            f"/control/v2/projects/{other_project.pk}/billing/versioned-balance/",secure=True,
        )
        self.assertEqual(result.status_code,404)
        self.assertNotIn("balances",result.data)

    def test_restricted_outbound_actual_https_atomic_meter_and_idempotency(self):
        purchase=self.make_purchase()
        with patch("apps.billing.event_plan_runtime.activation_runtime_ready",return_value=True):
            purchase=activate_paid_event_plan(
                workspace_id=self.project.account_id,purchase_id=purchase.pk,target_id=self.target,
            )
        # Real owner-only primitive prefill leaves six units for exact HTTPS
        # funding, fanout rollback, optional key, and final exhaustion tests.
        for index in range(6248):
            if index%500==0:
                with connection.cursor() as cursor:
                    cursor.execute(
                        """UPDATE hookstride_data.event_plan_meter_lots
                           SET authority_until=clock_timestamp()+interval '90 seconds'
                           WHERE purchase_id=%s""",(purchase.pk,),
                    )
            self.assertEqual(self.debit(),("payload-64kib-v1",4,False))
        self.assertEqual(self.debit(size=65537),("payload-64kib-v1",2,False))
        self._run_restricted_outbound("new")
        with connection.cursor() as cursor:
            cursor.execute(
                """SELECT count(*),sum(m.units) FROM hookstride_data.event_plan_meter_receipts m
                   JOIN hookstride_data.events e ON e.id=m.receipt_id
                   AND e.project_id=m.project_id"""
            )
            self.assertEqual(cursor.fetchone(),(5,6))
            cursor.execute(
                """SELECT m.payload_bytes,m.units,m.policy
                   FROM hookstride_data.event_plan_meter_receipts m
                   JOIN hookstride_data.events e ON e.id=m.receipt_id
                   WHERE e.idempotency_key='stable-raw'"""
            )
            self.assertEqual(cursor.fetchone(),(65537,2,"payload-64kib-v1"))
            cursor.execute("SELECT count(*) FROM hookstride_data.events")
            self.assertEqual(cursor.fetchone()[0],5)
            cursor.execute("SELECT count(*) FROM hookstride_data.delivery_outbox")
            self.assertEqual(cursor.fetchone()[0],5)
            cursor.execute("SELECT count(*) FROM hookstride_data.monthly_usage")
            self.assertEqual(cursor.fetchone()[0],0)
            cursor.execute("SELECT count(*) FROM hookstride_data.acceptance_receipts")
            self.assertEqual(cursor.fetchone()[0],4)
            cursor.execute(
                "SELECT count(*) FROM hookstride_data.acceptance_receipts "
                "WHERE scope='versioned-outbound'"
            )
            self.assertEqual(cursor.fetchone()[0],2)
            cursor.execute(
                "SELECT count(*) FROM hookstride_data.versioned_outbound_acceptance_witness",
            )
            self.assertEqual(cursor.fetchone()[0],0)
            cursor.execute(
                "SELECT consumed FROM hookstride_data.event_plan_meter_lots WHERE purchase_id=%s",
                (purchase.pk,),
            )
            self.assertEqual(cursor.fetchone()[0],25000)

        allowance=workspace_project_allowance(self.project.account_id)
        self.assertEqual((allowance.plan,allowance.limit,allowance.can_create),("flex",1,False))
        self.assertTrue(can_invite(self.project.account_id))
        self.assertTrue(workspace_plan_features(self.project.account_id)["included"]["bulk_replay"])
        response=self.client.get(self.prefix+"versioned-balance/",secure=True)
        self.assertEqual(response.status_code,200,response.data)
        self.assertEqual(response.data["balances"][0]["remaining"],0)
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT lot_id FROM hookstride_data.event_plan_meter_lots WHERE purchase_id=%s",
                (purchase.pk,),
            )
            lot_id=cursor.fetchone()[0]
        from apps.billing.versioned_lifecycle import reconcile_terminal

        self.assertEqual(reconcile_terminal(self.target),(0,0))
        self.assertEqual(effective_resource_plan(self.project.account_id),"flex")
        self.assertEqual(self._reconcile_lot(lot_id),"consumed")
        with self.assertRaises(WorkspacePlanUnavailable):
            effective_resource_plan(self.project.account_id)
        self.assertFalse(legacy_intake_allowed(self.project.account_id))
        unavailable=self.client.get(self.prefix+"versioned-balance/",secure=True)
        self.assertEqual(unavailable.status_code,503)
        self.assertIsNone(unavailable.data["balances"])

    def test_replay_schema_refuses_prior_draft_without_mutation(self):
        with connection.cursor() as cursor:
            cursor.execute(
                "CREATE TABLE hookstride_data.versioned_outbound_acceptance_witness "
                "(event_id uuid PRIMARY KEY)"
            )
        with (
            self.assertRaisesMessage(DatabaseError,"prior outbound witness schema is installed"),
            connection.cursor() as cursor,
        ):
            cursor.execute((ROOT/"dataplane/versioned_outbound_acceptance_witness.sql").read_text())
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT count(*) FROM pg_attribute "
                "WHERE attrelid='hookstride_data.events'::regclass "
                "AND attname='versioned_acceptance_xid'"
            )
            self.assertEqual(cursor.fetchone()[0],0)
            cursor.execute(
                "CREATE FUNCTION hookstride_data.event_plan_accept_outbound"
                "(bytea,text,text,text,jsonb) RETURNS boolean LANGUAGE sql AS 'SELECT false'"
            )
        with (
            self.assertRaisesMessage(DatabaseError,"prior outbound wrapper is installed"),
            connection.cursor() as cursor,
        ):
            cursor.execute((ROOT/"dataplane/event_plan_outbound_acceptance.sql").read_text())
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT to_regprocedure('hookstride_data.event_plan_accept_outbound"
                "(bytea,text,text,text,jsonb)') IS NOT NULL"
            )
            self.assertTrue(cursor.fetchone()[0])

    def test_restricted_actual_https_manual_replay_scope_and_exact_debit(self):
        purchase=self.make_purchase()
        with patch("apps.billing.event_plan_runtime.activation_runtime_ready",return_value=True):
            activate_paid_event_plan(
                workspace_id=self.project.account_id,purchase_id=purchase.pk,target_id=self.target,
            )
        self._run_restricted_outbound("replay")
        with connection.cursor() as cursor:
            cursor.execute(
                """SELECT kind,count(*),sum(units)
                   FROM hookstride_data.event_plan_meter_receipts GROUP BY kind ORDER BY kind"""
            )
            self.assertEqual(cursor.fetchall(),[("manual_replay",3,3),("outbound",1,2)])
            cursor.execute(
                """SELECT bool_and(m.payload_bytes=octet_length(original.payload::text))
                   FROM hookstride_data.event_plan_meter_receipts m
                   JOIN hookstride_data.events replayed ON replayed.id=m.receipt_id
                   JOIN hookstride_data.events original ON original.id=replayed.replayed_from
                   WHERE m.kind='manual_replay'"""
            )
            self.assertTrue(cursor.fetchone()[0])
            cursor.execute(
                "SELECT count(*) FROM hookstride_data.events WHERE replayed_from IS NOT NULL"
            )
            self.assertEqual(cursor.fetchone()[0],3)
            cursor.execute("SELECT count(*) FROM hookstride_data.delivery_outbox")
            self.assertEqual(cursor.fetchone()[0],3)
            cursor.execute("SELECT count(*) FROM hookstride_data.monthly_usage")
            self.assertEqual(cursor.fetchone()[0],0)
            cursor.execute("SELECT count(*) FROM hookstride_data.acceptance_receipts")
            self.assertEqual(cursor.fetchone()[0],4)
            cursor.execute(
                "SELECT count(*) FROM hookstride_data.acceptance_receipts "
                "WHERE scope='versioned-replay'"
            )
            self.assertEqual(cursor.fetchone()[0],1)

    def test_restricted_outbound_actual_https_grandfathered_event_credit(self):
        subscription,old=self.legacy_balance()
        purchase=self.make_purchase()
        new_lot,legacy_lot,_=self.handoff(purchase,subscription,old)
        self._run_restricted_outbound("legacy")
        self.assertEqual(self.consumed(legacy_lot),1)
        self.assertEqual(self.consumed(new_lot),0)
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT payload_bytes,units,policy FROM hookstride_data.event_plan_meter_receipts"
            )
            self.assertEqual(cursor.fetchone(),(65537,1,"event-v1"))
            cursor.execute("SELECT accepted FROM hookstride_data.monthly_usage")
            self.assertEqual(cursor.fetchone()[0],3)
            cursor.execute("SELECT count(*) FROM hookstride_data.events")
            self.assertEqual(cursor.fetchone()[0],1)
            cursor.execute("SELECT count(*) FROM hookstride_data.delivery_outbox")
            self.assertEqual(cursor.fetchone()[0],1)

    def test_versioned_witness_rejects_committed_event_and_unconsumed_marker(self):
        destination=uuid4()
        with connection.cursor() as cursor:
            cursor.execute((ROOT/"dataplane/versioned_outbound_acceptance_witness.sql").read_text())
            cursor.execute(
                "INSERT INTO hookstride_data.destinations(project_id,id) VALUES(%s,%s)",
                (self.project.pk,destination),
            )

        def create(cursor,event_id):
            fingerprint=hashlib.sha256(event_id.bytes).digest()
            cursor.execute(
                """INSERT INTO hookstride_data.events
                   (id,project_id,destination_id,event_type,payload)
                   VALUES(%s,%s,%s,'fixture.orphan','null'::jsonb)""",
                (event_id,self.project.pk,destination),
            )
            cursor.execute(
                "INSERT INTO hookstride_data.delivery_outbox "
                "(event_id,scope_project,scope_destination) "
                "VALUES(%s,%s,%s)",(event_id,self.project.pk,destination),
            )
            cursor.execute(
                """INSERT INTO hookstride_data.acceptance_receipts
                   (project_id,scope,idempotency_key,fingerprint,result)
                   VALUES(%s,'versioned-outbound',%s,%s,jsonb_build_array(jsonb_build_object(
                    'id',%s::uuid,'endpoint',%s::uuid,'event_type','fixture.orphan',
                    'status','pending')))""",
                (self.project.pk,str(event_id),fingerprint,event_id,destination),
            )
            return fingerprint

        def witness(cursor,event_id,fingerprint):
            cursor.execute(
                """INSERT INTO hookstride_data.versioned_outbound_acceptance_witness
                   (event_id,workspace_id,project_id,destination_id,target_id,receipt_scope,
                    receipt_key,receipt_fingerprint,raw_payload_bytes)
                   VALUES(%s,%s,%s,%s,%s,'versioned-outbound',%s,%s,4)""",
                (event_id,self.project.account_id,self.project.pk,destination,self.target,
                 str(event_id),fingerprint),
            )

        orphan=uuid4()
        with transaction.atomic(),connection.cursor() as cursor:
            fingerprint=create(cursor,orphan)
        with (
            self.assertRaisesMessage(DatabaseError,"acceptance is not from this transaction"),
            connection.cursor() as cursor,
        ):
            witness(cursor,orphan,fingerprint)
        with (
            self.assertRaisesMessage(DatabaseError,"acceptance creation transaction is immutable"),
            connection.cursor() as cursor,
        ):
            cursor.execute(
                "UPDATE hookstride_data.events SET versioned_acceptance_xid=pg_current_xact_id() "
                "WHERE id=%s",(orphan,),
            )
        with (
            self.assertRaisesMessage(DatabaseError,"acceptance witness has no fresh debit"),
            transaction.atomic(),
            connection.cursor() as cursor,
        ):
            fresh=uuid4()
            witness(cursor,fresh,create(cursor,fresh))
            cursor.execute(
                "DELETE FROM hookstride_data.versioned_outbound_acceptance_witness "
                "WHERE event_id=%s",
                (fresh,),
            )
        with (
            self.assertRaisesMessage(DatabaseError,"unconsumed acceptance transaction witness"),
            transaction.atomic(),
            connection.cursor() as cursor,
        ):
            fresh=uuid4()
            witness(cursor,fresh,create(cursor,fresh))
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT count(*) FROM hookstride_data.versioned_outbound_acceptance_witness",
            )
            self.assertEqual(cursor.fetchone()[0],0)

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
