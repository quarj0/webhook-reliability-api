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
from psycopg import Error, connect
from psycopg.conninfo import make_conninfo

from apps.billing.custom_checkout import digest, terms_for
from apps.billing.event_plan_authority import plan_price_snapshot, versioned_purchase_terms
from apps.billing.event_plan_runtime import (
    activate_paid_event_plan,
    legacy_intake_allowed,
    paid_purchase_activation_confirmed,
)
from apps.billing.go_escrow import GoEscrowConflict, _settle, require_legacy_intake_authority
from apps.billing.models import (
    BillingCheckoutIntent,
    EventPlanCheckoutPolicy,
    EventPlanCheckoutQuote,
    EventPlanLegacyReservation,
    EventPlanPurchase,
    WorkspaceGoAllocation,
)
from apps.billing.purchase_terms import snapshot_plan
from apps.billing.usd_pricing import RateObservation
from apps.billing.views import _reconcile_verified_payment
from apps.controlplane.models import BillingRecord
from apps.controlplane.passwordless import verified_user
from apps.webhooks.models import Account, Endpoint, Project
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
        if mode in ("hold","retention-team"):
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
                with transaction.atomic():
                    self.stamp_fixture_activation(second_purchase)
                    self.publish_fixture_lot(second_purchase)
                with connection.cursor() as cursor:
                    cursor.execute(
                        "SELECT hookstride_data.wake_event_plan_holds(%s,%s)",
                        (self.project.account_id,self.target),
                    )
                    self.assertEqual(cursor.fetchone(),(1,))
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
                with transaction.atomic():
                    self.stamp_fixture_activation(second_purchase)
                    self.publish_fixture_lot(second_purchase)
                with connection.cursor() as cursor:
                    cursor.execute(
                        "SELECT hookstride_data.wake_event_plan_holds(%s,%s)",
                        (self.project.account_id,self.target),
                    )
                    self.assertEqual(cursor.fetchone(),(1,))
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

    def test_versioned_team_retention_survives_project_downgrade_and_real_prune(self):
        purchase=self.make_purchase("team",250_000)
        with transaction.atomic():
            self.stamp_fixture_activation(purchase)
            lot=self.publish_fixture_lot(purchase)
        self._run_restricted_outbound("retention-team")
        self.assertEqual(self.consumed(lot),2)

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
