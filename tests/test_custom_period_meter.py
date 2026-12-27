"""Synthetic same-database paid Custom meter proof, not live checkout readiness."""
import hashlib
import os
import subprocess
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from pathlib import Path
from threading import Event
from time import sleep
from unittest import skipUnless
from unittest.mock import patch
from uuid import uuid4

import psycopg
from django.db import DatabaseError, connection, transaction
from django.test import TransactionTestCase
from psycopg.conninfo import make_conninfo

from apps.billing.custom_periods import pending_custom_period
from apps.billing.custom_runtime import (
    activate_paid_custom_period,
    request_custom_seal,
    reserve_pending_custom_period,
)
from apps.billing.usd_pricing import RateObservation
from apps.billing.views import _reconcile_verified_payment
from apps.controlplane.models import BillingRecord
from tests import test_custom_checkout_authority as checkout
from tests.test_billing_payment_intents import initialize


@checkout.CONFIG
class CustomDebitRuntimeTests(TransactionTestCase):
    setUp = checkout.CustomCheckoutAuthorityTests.setUp
    preview = checkout.CustomCheckoutAuthorityTests.preview
    quote = checkout.CustomCheckoutAuthorityTests.quote
    accepted = checkout.CustomCheckoutAuthorityTests.accepted
    intent = checkout.CustomCheckoutAuthorityTests.intent
    provider_verification = checkout.CustomCheckoutAuthorityTests.provider_verification

    def tearDown(self):
        # Cross-schema foreign keys in the actual EventPlan fixture require
        # removing only the disposable Go target before Django public flush.
        cfg=connection.settings_dict
        self.assertEqual((cfg["HOST"],cfg["NAME"]),("127.0.0.1","test_hookstride_source_test"))
        self.assertEqual(os.environ.get("RUNNER_ENVIRONMENT"),"github-hosted")
        with connection.cursor() as cursor:
            cursor.execute("DROP SCHEMA IF EXISTS hookstride_data CASCADE")
            cursor.execute(
                "SELECT EXISTS(SELECT FROM pg_roles WHERE rolname='event_plan_outbound_fixture')",
            )
            if cursor.fetchone()[0]:
                cursor.execute("DROP OWNED BY event_plan_outbound_fixture")
                cursor.execute("DROP ROLE event_plan_outbound_fixture")
        super().tearDown()

    @skipUnless(os.environ.get("HOOKSTRIDE_CUSTOM_TEST_GO_BINARY"), "requires real Go fixture")
    @patch(checkout.RUNTIME, return_value=True)
    @patch(checkout.INITIALIZE, side_effect=initialize)
    @patch(checkout.RATE)
    def test_actual_custom_meter_scope_atomicity_and_funded_retention(
        self, rate, provider, runtime,
    ):
        binary = os.environ["HOOKSTRIDE_CUSTOM_TEST_GO_BINARY"]
        cfg = connection.settings_dict
        self.assertEqual((cfg["HOST"], cfg["NAME"]), ("127.0.0.1", "test_hookstride_source_test"))
        dsn = make_conninfo(
            host=cfg["HOST"], port=cfg["PORT"], dbname=cfg["NAME"],
            user=cfg["USER"], password=cfg["PASSWORD"], sslmode="disable",
        )
        subprocess.run(
            [binary, "init-schema"], check=True, timeout=20,
            env={"HOOKSTRIDE_DATA_PLANE_DATABASE_URL": dsn, "PATH": os.defpath},
            capture_output=True,
        )
        workspace = self.project.account_id
        project = self.project.pk
        destination = uuid4()
        with connection.cursor() as cursor:
            cursor.execute(Path("dataplane/event_plan_meter.sql").read_text())
            cursor.execute(Path("dataplane/custom_period_foundation.sql").read_text())
            cursor.execute(Path("dataplane/versioned_outbound_acceptance_witness.sql").read_text())
            cursor.execute(Path("dataplane/custom_period_meter.sql").read_text())
            cursor.execute(Path("dataplane/event_plan_outbound_acceptance.sql").read_text())
            cursor.execute(
                "SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton",
            )
            target = cursor.fetchone()[0]
            cursor.execute("INSERT INTO hookstride_data.projects(id,config_expires_at) "
                           "VALUES(%s,clock_timestamp()+interval '5 minutes')", (project,))
            cursor.execute("INSERT INTO hookstride_data.workspace_intake_projects VALUES(%s,%s)",
                           (project, workspace))
            cursor.execute("INSERT INTO hookstride_data.destinations(project_id,id) VALUES(%s,%s)",
                           (project, destination))
            cursor.execute("CREATE ROLE custom_meter_untrusted NOLOGIN")
            cursor.execute(
                "SELECT has_table_privilege('custom_meter_untrusted',"
                "'hookstride_data.custom_funded_events','SELECT,INSERT,UPDATE'),"
                "has_function_privilege('custom_meter_untrusted',"
                "'hookstride_data.custom_debit_outbound(uuid,uuid,text,text,bytea,integer)',"
                "'EXECUTE')",
            )
            self.assertEqual(cursor.fetchone(), (False, False))
            cursor.execute("DROP ROLE custom_meter_untrusted")

        rate.return_value = RateObservation(Decimal("10"), self.now)
        quoted = self.quote()
        self.assertEqual(quoted.status_code, 201)
        self.assertEqual(self.intent(quoted.data).status_code, 201)
        charge = BillingRecord.objects.get()
        runtime.return_value = False
        with patch(checkout.VERIFY, return_value=self.provider_verification(charge)):
            self.assertEqual(_reconcile_verified_payment(charge.external_id), "succeeded")
        period = pending_custom_period(workspace)
        allocation = reserve_pending_custom_period(
            workspace_id=workspace, period_id=period.pk, target_id=target,
        )
        with connection.cursor() as cursor:
            cursor.execute(
                """INSERT INTO hookstride_data.custom_period_preparations
                   (period_id,workspace_id,target_id,billing_record_id,project_ids,allocated,
                    project_limit,retention_days,delivery_capacity_per_second,payload_policy,
                    terms_sha256,runtime_manifest_digest,expires_at)
                   VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,
                         clock_timestamp()+interval '5 minutes')""",
                (period.pk, workspace, target, period.record_id, [project], period.credit_units,
                 period.project_limit, period.retention_days, period.delivery_capacity_per_second,
                 period.payload_policy, allocation.terms_digest,
                 allocation.runtime_manifest_digest),
            )
        with patch("apps.billing.custom_runtime.activation_runtime_ready", return_value=True):
            activate_paid_custom_period(workspace_id=workspace, period_id=period.pk)
        period.refresh_from_db()

        def create_accepted(cursor, event, key, fingerprint, *, no_key=False):
            cursor.execute(
                """INSERT INTO hookstride_data.events
                   (id,project_id,destination_id,event_type,payload,idempotency_key,created_at)
                   VALUES(%s,%s,%s,'synthetic.custom','{}'::jsonb,%s,clock_timestamp())""",
                (event, project, destination, None if no_key else key),
            )
            cursor.execute("INSERT INTO hookstride_data.delivery_outbox "
                           "(event_id,scope_project,scope_destination) VALUES(%s,%s,%s)",
                           (event, project, destination))
            cursor.execute(
                """INSERT INTO hookstride_data.acceptance_receipts
                   (project_id,scope,idempotency_key,fingerprint,result)
                   VALUES(%s,%s,%s,%s,jsonb_build_array(jsonb_build_object(
                      'id',%s::text,'endpoint',%s::text,
                      'event_type','synthetic.custom','status','pending')))""",
                (project, "versioned-outbound" if no_key else str(destination),
                 key, fingerprint, event, destination),
            )

        def create_witness(cursor, event, key, fingerprint, size, *, no_key=False):
            cursor.execute(
                """INSERT INTO hookstride_data.versioned_outbound_acceptance_witness
                   (event_id,workspace_id,project_id,destination_id,target_id,receipt_scope,
                    receipt_key,receipt_fingerprint,raw_payload_bytes)
                   VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (event,workspace,project,destination,target,
                 "versioned-outbound" if no_key else str(destination),key,fingerprint,size),
            )

        def consume_witness(cursor,event):
            cursor.execute("DELETE FROM hookstride_data.versioned_outbound_acceptance_witness "
                           "WHERE event_id=%s", (event,))

        def debit(cursor, event, key, fingerprint, size, requested_project=project,
                  *, no_key=False):
            cursor.execute("SELECT hookstride_data.custom_debit_outbound(%s,%s,%s,%s,%s,%s)",
                           (requested_project,event,
                            "versioned-outbound" if no_key else str(destination),
                            key,fingerprint,size))
            return cursor.fetchone()[0]

        def consumed():
            with connection.cursor() as cursor:
                cursor.execute("SELECT consumed FROM hookstride_data.custom_period_grants "
                               "WHERE period_id=%s", (period.pk,))
                return cursor.fetchone()[0]

        accepted = []
        for size, units in ((1,1),(65536,1),(65537,2),(131073,3),(262144,4)):
            event, key, fingerprint = uuid4(), str(uuid4()), os.urandom(32)
            with transaction.atomic(), connection.cursor() as cursor:
                create_accepted(cursor,event,key,fingerprint)
                create_witness(cursor,event,key,fingerprint,size)
                self.assertEqual(debit(cursor,event,key,fingerprint,size), units)
                consume_witness(cursor,event)
                self.assertEqual(debit(cursor,event,key,fingerprint,42), units)
            accepted.append((event,key,fingerprint,size,units))
        internal_event=uuid4()
        internal_fingerprint=os.urandom(32)
        with transaction.atomic(), connection.cursor() as cursor:
            create_accepted(cursor,internal_event,str(internal_event),internal_fingerprint,no_key=True)
            create_witness(cursor,internal_event,str(internal_event),internal_fingerprint,20,no_key=True)
            self.assertEqual(debit(
                cursor,internal_event,str(internal_event),internal_fingerprint,20,no_key=True,
            ),1)
            consume_witness(cursor,internal_event)
        self.assertEqual(consumed(),12)
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT count(*),sum(charged_units),min(retention_days),"
                "max(delivery_capacity_per_second) FROM hookstride_data.custom_funded_events",
            )
            self.assertEqual(cursor.fetchone(), (6,12,120,100))
        event,key,fingerprint,size,units=accepted[0]
        for params in ((event,key,bytes(32),size,project),(event,key,fingerprint,size,uuid4()),
                       (uuid4(),key,fingerprint,size,project)):
            with (self.assertRaises(DatabaseError), transaction.atomic(),
                  connection.cursor() as cursor):
                debit(cursor,*params)
        self.assertEqual(consumed(),12)
        bad_event,bad_key,bad_fingerprint=uuid4(),str(uuid4()),os.urandom(32)
        with self.assertRaises(RuntimeError), transaction.atomic(), connection.cursor() as cursor:
            create_accepted(cursor,bad_event,bad_key,bad_fingerprint)
            create_witness(cursor,bad_event,bad_key,bad_fingerprint,65537)
            self.assertEqual(debit(cursor,bad_event,bad_key,bad_fingerprint,65537),2)
            raise RuntimeError("synthetic acceptance transaction failed")
        self.assertEqual(consumed(),12)
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT EXISTS(SELECT FROM hookstride_data.events WHERE id=%s)", (bad_event,),
            )
            self.assertFalse(cursor.fetchone()[0])
        # The previous committed event/receipt/outbox cannot be retroactively
        # stamped as a new current acceptance, even with valid scope/bytes.
        orphan,orphan_key,orphan_fingerprint=uuid4(),str(uuid4()),os.urandom(32)
        with transaction.atomic(), connection.cursor() as cursor:
            create_accepted(cursor,orphan,orphan_key,orphan_fingerprint)
        with self.assertRaises(DatabaseError), transaction.atomic(), connection.cursor() as cursor:
            create_witness(cursor,orphan,orphan_key,orphan_fingerprint,1)
        with self.assertRaises(DatabaseError), transaction.atomic(), connection.cursor() as cursor:
            debit(cursor,orphan,orphan_key,orphan_fingerprint,1)
        self.assertEqual(consumed(),12)
        with self.assertRaises(DatabaseError), transaction.atomic(), connection.cursor() as cursor:
            cursor.execute("UPDATE hookstride_data.custom_period_grants SET consumed=consumed+1 "
                           "WHERE period_id=%s", (period.pk,))
        self.assertEqual(consumed(),12)

        # Real row lock held by a second connection cannot authorize stale
        # source/project state. Retryable NOWAIT refusal rolls back all rows.
        with psycopg.connect(dsn) as competing:
            competing.execute("SELECT id FROM public.webhooks_project WHERE id=%s FOR UPDATE",
                              (project,))
            with (
                self.assertRaises(DatabaseError) as locked,
                transaction.atomic(), connection.cursor() as cursor,
            ):
                create_accepted(cursor,bad_event,bad_key,bad_fingerprint)
                create_witness(cursor,bad_event,bad_key,bad_fingerprint,1)
                debit(cursor,bad_event,bad_key,bad_fingerprint,1)
            self.assertEqual(locked.exception.__cause__.sqlstate,"55P03")
        self.assertEqual(consumed(),12)

        # Real advisory contention fails closed without waiting while holding
        # other acceptance locks. A separate fresh witness must then recheck
        # configuration expiry immediately before debit.
        started=Event()

        def wait_for_authority():
            try:
                with psycopg.connect(dsn) as worker, worker.cursor() as cursor:
                    create_accepted(cursor,bad_event,bad_key,bad_fingerprint)
                    started.set()
                    create_witness(cursor,bad_event,bad_key,bad_fingerprint,1)
                    debit(cursor,bad_event,bad_key,bad_fingerprint,1)
            except psycopg.Error as exc:
                return exc.sqlstate
            return "accepted"

        with ThreadPoolExecutor(max_workers=1) as pool, psycopg.connect(dsn) as competing:
            competing.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
                              (f"hookstride-go-escrow:{workspace}",))
            waiting=pool.submit(wait_for_authority)
            self.assertTrue(started.wait(5))
            self.assertEqual(waiting.result(timeout=10),"HSB02")
        self.assertEqual(consumed(),12)
        with (self.assertRaises(DatabaseError) as expired, transaction.atomic(),
              connection.cursor() as cursor):
            cursor.execute("UPDATE hookstride_data.projects SET config_expires_at="
                           "clock_timestamp()+interval '200 milliseconds' WHERE id=%s", (project,))
            create_accepted(cursor,bad_event,bad_key,bad_fingerprint)
            create_witness(cursor,bad_event,bad_key,bad_fingerprint,1)
            sleep(0.3)
            debit(cursor,bad_event,bad_key,bad_fingerprint,1)
        self.assertEqual(expired.exception.__cause__.sqlstate,"HSB02")
        self.assertEqual(consumed(),12)
        # Exercise the same actual TLS event adapter and narrow DB runtime
        # login already proved for EventPlan. Route selection is financial
        # authority, not a workspace flag or a second backend path.
        runner=os.environ.get("HOOKSTRIDE_VERSIONED_OUTBOUND_TEST_BINARY")
        self.assertTrue(runner and Path(runner).is_file())
        second,foreign,foreign_project=uuid4(),uuid4(),uuid4()
        with connection.cursor() as cursor:
            cursor.execute("INSERT INTO hookstride_data.projects(id,config_expires_at) "
                           "VALUES(%s,clock_timestamp()+interval '2 hours')",(foreign_project,))
            cursor.execute("INSERT INTO hookstride_data.destinations(project_id,id) VALUES"
                           "(%s,%s),(%s,%s)",(project,second,foreign_project,foreign))
            for name,scope,revoked in (
                ("write","events:write",False),("read","events:read",False),
                ("revoked","events:write",True),
            ):
                api_digest=hashlib.sha256(f"whrk_synthetic_event_plan_{name}".encode()).digest()
                cursor.execute(
                    """INSERT INTO hookstride_data.api_keys(digest,project_id,scopes,revoked_at)
                       VALUES(%s,%s,ARRAY[%s]::text[],CASE WHEN %s THEN clock_timestamp() END)""",
                    (api_digest,project,scope,revoked),
                )
            cursor.execute("CREATE ROLE event_plan_outbound_fixture LOGIN NOINHERIT "
                           "PASSWORD 'synthetic-event-plan-outbound'")
            cursor.execute("GRANT USAGE ON SCHEMA hookstride_data TO event_plan_outbound_fixture")
            cursor.execute("GRANT EXECUTE ON FUNCTION hookstride_data.event_plan_accept_outbound"
                           "(bytea,text,text,text,jsonb) TO event_plan_outbound_fixture")
            cursor.execute(
                """INSERT INTO hookstride_data.event_plan_outbound_runtime
                   (singleton,login_oid,target_id,runtime_manifest_digest,authority_until)
                   VALUES(true,'event_plan_outbound_fixture'::regrole::oid,%s,%s,
                          clock_timestamp()+interval '100 seconds')""",
                (target,allocation.runtime_manifest_digest),
            )
            cursor.execute("UPDATE hookstride_data.custom_period_grants SET authority_until="
                           "clock_timestamp()+interval '100 seconds' WHERE period_id=%s",
                           (period.pk,))
        runtime_dsn=make_conninfo(
            host=cfg["HOST"],port=cfg["PORT"],dbname=cfg["NAME"],
            user="event_plan_outbound_fixture",password="synthetic-event-plan-outbound",
            sslmode="disable",
        )

        def invoke(mode):
            result=subprocess.run(
                [runner,"-test.run","^TestVersionedOutboundRestrictedHTTPS$","-test.v"],
                timeout=50,check=False,capture_output=True,text=True,
                env={
                    "PATH":os.defpath,"RUNNER_ENVIRONMENT":"github-hosted",
                    "HOOKSTRIDE_VERSIONED_OUTBOUND_TEST_DSN":runtime_dsn,
                    "HOOKSTRIDE_VERSIONED_OUTBOUND_FIRST":str(destination),
                    "HOOKSTRIDE_VERSIONED_OUTBOUND_SECOND":str(second),
                    "HOOKSTRIDE_VERSIONED_OUTBOUND_FOREIGN":str(foreign),
                    "HOOKSTRIDE_VERSIONED_OUTBOUND_MODE":mode,
                },
            )
            self.assertEqual(result.returncode,0,result.stdout[-4000:]+result.stderr[-1000:])
            self.assertIn("--- PASS: TestVersionedOutboundRestrictedHTTPS",result.stdout)

        with connection.cursor() as cursor:
            cursor.execute("UPDATE hookstride_data.event_plan_outbound_runtime "
                           "SET runtime_manifest_digest=%s",("f"*64,))
        invoke("custom-drift")
        self.assertEqual(consumed(),12)
        with connection.cursor() as cursor:
            cursor.execute("UPDATE hookstride_data.event_plan_outbound_runtime "
                           "SET runtime_manifest_digest=%s",(allocation.runtime_manifest_digest,))
        invoke("custom")
        # two units for original, two fan-out, one no-key, four maximum;
        # concurrent/canonical duplicate, foreign and malformed never debit.
        self.assertEqual(consumed(),21)
        with connection.cursor() as cursor:
            cursor.execute("SELECT count(*) FROM hookstride_data.event_plan_meter_receipts")
            self.assertEqual(cursor.fetchone()[0],0)
            cursor.execute(
                "SELECT count(*) FROM hookstride_data.versioned_outbound_acceptance_witness",
            )
            self.assertEqual(cursor.fetchone()[0],0)

        # Current source stop blocks new debit although funded receipt survives.
        request_custom_seal(workspace_id=workspace, period_id=period.pk)
        with (self.assertRaises(DatabaseError) as denied, transaction.atomic(),
              connection.cursor() as cursor):
            create_accepted(cursor,bad_event,bad_key,bad_fingerprint)
            create_witness(cursor,bad_event,bad_key,bad_fingerprint,1)
            debit(cursor,bad_event,bad_key,bad_fingerprint,1)
        self.assertEqual(denied.exception.__cause__.sqlstate,"HSB02")
        self.assertEqual(consumed(),21)
        with connection.cursor() as cursor:
            self.assertEqual(debit(cursor,event,key,fingerprint,size),units)
        invoke("custom-stop")
        self.assertEqual(consumed(),21)
