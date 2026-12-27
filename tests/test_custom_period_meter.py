"""Synthetic same-database paid Custom meter proof, not live checkout readiness."""
import base64
import hashlib
import json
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
from django.test import TransactionTestCase, override_settings
from psycopg.conninfo import make_conninfo

from apps.billing.custom_periods import pending_custom_period
from apps.billing.custom_runtime import (
    activate_paid_custom_period,
    custom_workspace_active_terms,
    custom_workspace_resource_plan,
    request_custom_seal,
    reserve_pending_custom_period,
)
from apps.billing.usd_pricing import RateObservation
from apps.billing.views import _reconcile_verified_payment
from apps.controlplane.go_inbound_sync import seal_managed_source_projection
from apps.controlplane.models import BillingRecord
from apps.controlplane.passwordless import verified_user
from apps.ingress.models import EventRoute, IncomingSource
from apps.webhooks.models import Endpoint, Project
from tests import test_custom_checkout_authority as checkout
from tests.project_fixtures import create_test_project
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

    def _run_restricted_inbound(self, target, period_id, manifest):
        runner=os.environ.get("HOOKSTRIDE_VERSIONED_INBOUND_TEST_BINARY")
        self.assertTrue(runner and Path(runner).is_file())
        encryption_key=b"b"*32
        secret="synthetic-versioned-custom-source-secret"
        foreign_owner=verified_user(
            email=f"versioned-inbound-foreign-{uuid4()}@example.invalid",
            workspace_name="Foreign inbound fixture",
        )
        foreign_project=create_test_project(foreign_owner)
        with override_settings(
            WEBHOOK_INGRESS_ENCRYPTION_KEY=base64.b64encode(encryption_key).decode(),
        ):
            source=IncomingSource.objects.create(
                project=self.project,name="Scoped Custom",provider="custom",
                go_managed=True,signing_secret=secret,
            )
            foreign_source=IncomingSource.objects.create(
                project=foreign_project,name="Other Custom",provider="custom",
                go_managed=True,signing_secret=secret,
            )
            endpoints=[Endpoint.objects.create(
                project=self.project,name=f"Versioned inbound {index}",
                url=f"https://example.invalid/inbound/{index}",
            ) for index in range(2)]
            for endpoint in endpoints:
                EventRoute.objects.create(
                    source=source,endpoint=endpoint,event_pattern="fixture.fanout",
                )
            sealed,revisions=seal_managed_source_projection(
                self.project.pk,encryption_key,fleet=True,
            )
            foreign_sealed,foreign_revisions=seal_managed_source_projection(
                foreign_project.pk,encryption_key,fleet=True,
            )
        snapshot=dict(sealed)[source.pk]
        foreign_snapshot=dict(foreign_sealed)[foreign_source.pk]
        foreign_destination=uuid4()
        activation,foreign_activation=uuid4(),uuid4()
        with connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO hookstride_data.projects(id,config_expires_at) "
                "VALUES(%s,clock_timestamp()+interval '2 hours')",(foreign_project.pk,),
            )
            cursor.execute(
                "INSERT INTO hookstride_data.workspace_intake_projects "
                "(project_id,workspace_id) VALUES(%s,%s)",
                (foreign_project.pk,foreign_project.account_id),
            )
            for endpoint in endpoints:
                cursor.execute(
                    "INSERT INTO hookstride_data.destinations(project_id,id) VALUES(%s,%s)",
                    (self.project.pk,endpoint.pk),
                )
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
            cursor.execute(
                """INSERT INTO hookstride_data.event_plan_inbound_source_projection
                   (source_id,project_id,workspace_id,target_id,custom_period_id,activation_id,provider,
                    source_revision,snapshot_sha256,expires_at)
                   VALUES(%s,%s,%s,%s,%s,%s,'custom',%s,%s,
                          clock_timestamp()+interval '100 seconds')""",
                (source.pk,self.project.pk,self.project.account_id,target,period_id,activation,
                 revisions[source.pk],hashlib.sha256(snapshot).digest()),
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
                    (target,manifest),
                )
                cursor.execute(
                    """UPDATE hookstride_data.custom_period_grants
                       SET authority_until=clock_timestamp()+interval '100 seconds'
                       WHERE workspace_id=%s AND sealed_at IS NULL""",(self.project.account_id,),
                )
            cfg=connection.settings_dict
            self.assertEqual(cfg["NAME"],"test_hookstride_source_test")
            dsn=make_conninfo(
                host=cfg["HOST"],port=cfg["PORT"],dbname=cfg["NAME"],
                user="event_plan_inbound_fixture",password="synthetic-event-plan-inbound",
                sslmode="disable",
            )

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
                    },
                )
                self.assertEqual(result.returncode,0,result.stdout[-4000:])
                self.assertIn("--- PASS: TestVersionedInboundRestrictedHTTPS",result.stdout)


            invoke("custom")
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT count(*),sum(charged_units),sum(routed) "
                    "FROM hookstride_data.custom_funded_inbound_receipts",
                )
                self.assertEqual(cursor.fetchone(),(2,3,2))
                cursor.execute(
                    "SELECT count(*),min(retention_days),min(delivery_capacity_per_second) "
                    "FROM hookstride_data.custom_funded_delivery_terms "
                    "WHERE event_id IN (SELECT event_id FROM "
                    "hookstride_data.custom_inbound_funded_deliveries)",
                )
                self.assertEqual(cursor.fetchone(),(2,120,100))
                cursor.execute(
                    "SELECT count(*) FROM hookstride_data.versioned_inbound_acceptance_witness",
                )
                self.assertEqual(cursor.fetchone()[0],0)
                cursor.execute("SELECT count(*) FROM hookstride_data.event_plan_meter_receipts")
                self.assertEqual(cursor.fetchone()[0],0)
        finally:
            with connection.cursor() as cursor:
                cursor.execute("DROP OWNED BY event_plan_inbound_fixture")
                cursor.execute("DROP ROLE event_plan_inbound_fixture")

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
            cursor.execute(Path("dataplane/custom_scope_roster.sql").read_text())
            cursor.execute(Path("dataplane/versioned_outbound_acceptance_witness.sql").read_text())
            cursor.execute(Path("dataplane/custom_period_meter.sql").read_text())
            cursor.execute(Path("dataplane/event_plan_outbound_acceptance.sql").read_text())
            cursor.execute(Path("dataplane/event_plan_inbound_acceptance.sql").read_text())
            cursor.execute(Path("dataplane/custom_inbound_meter.sql").read_text())
            cursor.execute(Path("dataplane/custom_financial_reconciliation.sql").read_text())
            cursor.execute(Path("dataplane/custom_scope_publisher.sql").read_text())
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
        self.assertIsNone(custom_workspace_resource_plan(workspace))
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

        self._run_restricted_inbound(target, period.pk, allocation.runtime_manifest_digest)
        self.assertEqual(consumed(),24)

        self.assertEqual(custom_workspace_resource_plan(workspace),("custom",period.project_limit))
        terms=custom_workspace_active_terms(workspace)
        self.assertFalse(terms["runtime_available"])
        self.assertEqual((terms["consumed_units"],terms["remaining_units"]),
                         (24,period.credit_units-24))
        # Current scope may change without rewriting the immutable activation
        # roster, original payment/project, or any historical funded debit.
        new_project=Project.objects.create(
            account_id=workspace,name="Replacement paid project",slug="replacement-paid",
            django_admission_epoch=uuid4(),
        )
        Project.objects.filter(pk=project).update(django_admission_epoch=uuid4())
        new_destination=uuid4()
        new_key=hashlib.sha256(b"synthetic-custom-replacement").digest()
        publisher_login="custom_scope_publisher_fixture"
        with connection.cursor() as cursor:
            cursor.execute("INSERT INTO hookstride_data.projects(id,config_expires_at) "
                           "VALUES(%s,clock_timestamp()+interval '5 minutes')",(new_project.pk,))
            cursor.execute("INSERT INTO hookstride_data.workspace_intake_projects VALUES(%s,%s)",
                           (new_project.pk,workspace))
            cursor.execute("INSERT INTO hookstride_data.destinations(project_id,id) VALUES(%s,%s)",
                           (new_project.pk,new_destination))
            cursor.execute("INSERT INTO hookstride_data.api_keys(digest,project_id,scopes) "
                           "VALUES(%s,%s,ARRAY['events:write'])",(new_key,new_project.pk))
            cursor.execute("CREATE ROLE custom_scope_publisher_fixture LOGIN NOINHERIT "
                           "PASSWORD 'synthetic-custom-scope-publisher'")
            cursor.execute("GRANT USAGE ON SCHEMA hookstride_data "
                           "TO custom_scope_publisher_fixture")
            cursor.execute("GRANT EXECUTE ON FUNCTION hookstride_data.refresh_custom_period_scope"
                           "(uuid,uuid,uuid) TO custom_scope_publisher_fixture")
            cursor.execute("INSERT INTO hookstride_data.custom_scope_publisher_runtime "
                           "VALUES(true,'custom_scope_publisher_fixture'::regrole::oid,%s,%s,"
                           "clock_timestamp()+interval '110 seconds')",
                           (target,allocation.runtime_manifest_digest))
        publisher_dsn=make_conninfo(
            host=cfg["HOST"],port=cfg["PORT"],dbname=cfg["NAME"],user=publisher_login,
            password="synthetic-custom-scope-publisher",sslmode="disable",
        )

        def refresh_scope():
            with psycopg.connect(publisher_dsn) as db:
                return db.execute(
                    "SELECT hookstride_data.refresh_custom_period_scope(%s,%s,%s)",
                    (workspace,target,period.pk),
                ).fetchone()[0]

        unprojected=Project.objects.create(
            account_id=workspace,name="Unprojected fixture",slug="unprojected-paid",
            django_admission_epoch=uuid4(),
        )
        with self.assertRaises(psycopg.Error):
            refresh_scope()
        Project.objects.filter(pk=unprojected.pk).update(is_active=False)
        Project.objects.filter(pk=project).update(is_active=False)
        self.assertIsNotNone(refresh_scope())
        self.assertEqual(custom_workspace_resource_plan(workspace),("custom",period.project_limit))
        with connection.cursor() as cursor:
            cursor.execute("SELECT project_id FROM hookstride_data.custom_period_current_projects "
                           "WHERE period_id=%s",(period.pk,))
            self.assertEqual(cursor.fetchall(),[(new_project.pk,)])
            cursor.execute("SELECT project_id FROM hookstride_data.custom_period_projects "
                           "WHERE period_id=%s",(period.pk,))
            self.assertEqual(cursor.fetchall(),[(project,)])
        with psycopg.connect(publisher_dsn) as db:
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                db.execute("SELECT * FROM hookstride_data.custom_period_current_projects")
            db.rollback()
            with self.assertRaises(psycopg.Error):
                db.execute("SELECT hookstride_data.refresh_custom_period_scope(%s,%s,%s)",
                           (uuid4(),target,period.pk))
            db.rollback()
        with self.assertRaises(DatabaseError),transaction.atomic(),connection.cursor() as cursor:
            cursor.execute("DELETE FROM hookstride_data.custom_period_current_projects "
                           "WHERE period_id=%s",
                           (period.pk,))
        with psycopg.connect(runtime_dsn) as db:
            accepted=db.execute(
                "SELECT * FROM hookstride_data.event_plan_accept_outbound(%s,%s,%s,%s,%s::jsonb)",
                (new_key,str(new_destination),"replacement-charge",
                 json.dumps([{"endpoint":str(new_destination),"event_type":"fixture.replacement",
                              "payload":1}]),json.dumps({str(new_destination):"1"})),
            ).fetchone()
            self.assertFalse(accepted[1])
        self.assertEqual(consumed(),25)
        # Restore the original only in this disposable fixture so its
        # historical duplicate and source-stop regressions remain meaningful.
        Project.objects.filter(pk=project).update(is_active=True)
        self.assertIsNotNone(refresh_scope())
        with connection.cursor() as cursor:
            cursor.execute("SELECT count(*) FROM hookstride_data.custom_period_project_history "
                           "WHERE period_id=%s",(period.pk,))
            self.assertEqual(cursor.fetchone()[0],2)
        # Fifty additional sequential same-workspace projects reuse concurrent
        # purchased slots. Actual restricted admission charges each once; the
        # historical detail survives beyond 50 without a lifetime project cap.
        with connection.cursor() as cursor:
            cursor.execute("UPDATE hookstride_data.custom_scope_publisher_runtime "
                           "SET authority_until=clock_timestamp()+interval '110 seconds'")
            cursor.execute("UPDATE hookstride_data.event_plan_outbound_runtime "
                           "SET authority_until=clock_timestamp()+interval '110 seconds'")
        for index in range(50):
            transient=Project.objects.create(
                account_id=workspace,name=f"Churn fixture {index}",slug=f"churn-paid-{index}",
                django_admission_epoch=uuid4(),
            )
            endpoint=uuid4()
            transient_key=os.urandom(32)
            with connection.cursor() as cursor:
                cursor.execute("INSERT INTO hookstride_data.projects(id,config_expires_at) "
                               "VALUES(%s,clock_timestamp()+interval '5 minutes')",(transient.pk,))
                cursor.execute("INSERT INTO hookstride_data.workspace_intake_projects "
                               "VALUES(%s,%s)",(transient.pk,workspace))
                cursor.execute("INSERT INTO hookstride_data.destinations(project_id,id) "
                               "VALUES(%s,%s)",(transient.pk,endpoint))
                cursor.execute("INSERT INTO hookstride_data.api_keys(digest,project_id,scopes) "
                               "VALUES(%s,%s,ARRAY['events:write'])",(transient_key,transient.pk))
            self.assertIsNotNone(refresh_scope())
            with psycopg.connect(runtime_dsn) as db:
                row=db.execute(
                    "SELECT * FROM hookstride_data.event_plan_accept_outbound"
                    "(%s,%s,%s,%s,%s::jsonb)",
                    (transient_key,str(endpoint),f"churn-{index}",
                     json.dumps([{"endpoint":str(endpoint),"event_type":"fixture.churn","payload":1}]),
                     json.dumps({str(endpoint):"1"})),
                ).fetchone()
                self.assertFalse(row[1])
            Project.objects.filter(pk=transient.pk).update(is_active=False)
        self.assertIsNotNone(refresh_scope())
        compact_usage={
            "kind":"target-project-usage-v1","project_count":52,"consumed":75,
            "period_id":str(period.pk),"target_id":str(target),
        }
        self.assertEqual(consumed(),75)
        with connection.cursor() as cursor:
            cursor.execute("SELECT count(*) FROM hookstride_data.custom_period_project_history "
                           "WHERE period_id=%s",(period.pk,))
            self.assertEqual(cursor.fetchone()[0],52)
            cursor.execute("SELECT count(*) FROM hookstride_data.custom_period_current_projects "
                           "WHERE period_id=%s",(period.pk,))
            self.assertEqual(cursor.fetchone()[0],2)

        # Current source stop blocks new debit although funded receipt survives.
        request_custom_seal(workspace_id=workspace, period_id=period.pk)
        with (self.assertRaises(DatabaseError) as denied, transaction.atomic(),
              connection.cursor() as cursor):
            create_accepted(cursor,bad_event,bad_key,bad_fingerprint)
            create_witness(cursor,bad_event,bad_key,bad_fingerprint,1)
            debit(cursor,bad_event,bad_key,bad_fingerprint,1)
        self.assertEqual(denied.exception.__cause__.sqlstate,"HSB02")
        self.assertEqual(consumed(),75)
        with connection.cursor() as cursor:
            self.assertEqual(debit(cursor,event,key,fingerprint,size),units)
        invoke("custom-stop")
        self.assertEqual(consumed(),75)


        # Actual bounded project counter covers outbound and distinct inbound
        # without charging routed children. Direct source or target-only seal
        # cannot commit, and the exact atomic settlement is idempotent.
        with connection.cursor() as cursor:
            cursor.execute("SELECT hookstride_data.custom_financial_usage(%s,%s)::text",
                           (period.pk,workspace))
            self.assertEqual(json.loads(cursor.fetchone()[0]),compact_usage)
        with self.assertRaises(DatabaseError),transaction.atomic(),connection.cursor() as cursor:
            cursor.execute("UPDATE hookstride_data.custom_period_project_usage SET consumed=25 "
                           "WHERE period_id=%s",(period.pk,))
        with self.assertRaises(DatabaseError),transaction.atomic(),connection.cursor() as cursor:
            cursor.execute("UPDATE public.billing_customgoperiodallocation "
                           "SET sealed_at=clock_timestamp(),reconciled_at=clock_timestamp(),"
                           "consumed=25,project_usage=%s::jsonb WHERE period_id=%s",
                           ('{"'+str(project)+'":24}',period.pk))
        with self.assertRaises(DatabaseError),transaction.atomic(),connection.cursor() as cursor:
            cursor.execute("UPDATE hookstride_data.custom_period_grants "
                           "SET sealed_at=clock_timestamp(),authority_until=NULL "
                           "WHERE period_id=%s",
                           (period.pk,))
        self.assertIsNone(refresh_scope())
        self.assertIsNone(refresh_scope())
        with connection.cursor() as cursor:
            cursor.execute("DROP OWNED BY custom_scope_publisher_fixture")
            cursor.execute("DROP ROLE custom_scope_publisher_fixture")
        allocation.refresh_from_db()
        self.assertEqual(allocation.consumed,75)
        self.assertEqual(allocation.project_usage,compact_usage)
        self.assertIsNotNone(allocation.reconciled_at)
        with connection.cursor() as cursor:
            cursor.execute("SELECT sealed_at,authority_until,consumed "
                           "FROM hookstride_data.custom_period_grants WHERE period_id=%s",
                           (period.pk,))
            self.assertEqual(cursor.fetchone(),(allocation.sealed_at,None,75))

        with self.assertRaises(DatabaseError),transaction.atomic(),connection.cursor() as cursor:
            cursor.execute("DELETE FROM public.billing_customgoperiodallocation WHERE period_id=%s",
                           (period.pk,))
        allocation.refresh_from_db()
        self.assertEqual(allocation.consumed,75)
