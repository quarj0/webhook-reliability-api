"""Synthetic same-database paid Custom meter proof, not live checkout readiness."""
import base64
import hashlib
import json
import os
import subprocess
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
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
from django.utils import timezone
from psycopg.conninfo import make_conninfo

from apps.billing.custom_periods import pending_custom_period
from apps.billing.custom_runtime import (
    activate_paid_custom_period,
    custom_workspace_active_terms,
    custom_workspace_resource_plan,
    request_custom_seal,
    reserve_pending_custom_period,
)
from apps.billing.event_plan_free import activate_free_period, seal_free_for_custom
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
            for role in ("event_plan_inbound_fixture","event_plan_polling_fixture",
                         "custom_scope_publisher_fixture","custom_dispatch_fixture_worker",
                         "custom_dispatch_fixture_legacy","custom_dispatch_fixture_publisher",
                         "event_plan_hold_worker_fixture"):
                cursor.execute("SELECT EXISTS(SELECT FROM pg_roles WHERE rolname=%s)",(role,))
                if cursor.fetchone()[0]:
                    cursor.execute(f"DROP OWNED BY {role}")
                    cursor.execute(f"DROP ROLE {role}")
        super().tearDown()

    def _run_restricted_inbound(
        self,target,period_id,manifest,polling_destination=None,prior_plan_receipts=0,
    ):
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
                project=self.project,name="Versioned inbound HTTP",
                url="https://example.invalid/inbound/http",
            )]
            if polling_destination:
                endpoints.append(Endpoint.objects.get(pk=polling_destination,project=self.project))
            else:
                endpoints.append(Endpoint.objects.create(
                    project=self.project,name="Versioned inbound second HTTP",
                    url="https://example.invalid/inbound/second",
                ))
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
                    "INSERT INTO hookstride_data.destinations(project_id,id,transport) "
                    "VALUES(%s,%s,%s) ON CONFLICT DO NOTHING",
                    (self.project.pk,endpoint.pk,endpoint.transport),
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

            original_receipt=None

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
                        "HOOKSTRIDE_VERSIONED_INBOUND_ORIGINAL_RECEIPT":str(original_receipt or ""),
                    },
                )
                self.assertEqual(result.returncode,0,result.stdout[-4000:])
                self.assertIn("--- PASS: TestVersionedInboundRestrictedHTTPS",result.stdout)


            invoke("custom")
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT id FROM hookstride_data.inbound_receipts "
                    "WHERE project_id=%s AND source_id=%s AND external_id='fanout-one'",
                    (self.project.pk,source.pk),
                )
                original_receipt=cursor.fetchone()[0]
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
                self.assertEqual(cursor.fetchone()[0],prior_plan_receipts)
        except BaseException:
            with connection.cursor() as cursor:
                cursor.execute("DROP OWNED BY event_plan_inbound_fixture")
                cursor.execute("DROP ROLE event_plan_inbound_fixture")
            raise
        return invoke, source.pk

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
            cursor.execute(Path("dataplane/event_plan_financial_reconciliation.sql").read_text())
            cursor.execute(Path("dataplane/custom_period_foundation.sql").read_text())
            cursor.execute(Path("dataplane/custom_scope_roster.sql").read_text())
            cursor.execute(Path("dataplane/versioned_outbound_acceptance_witness.sql").read_text())
            for filename in (
                "polling_control_authority.sql","polling_runtime_authority.sql",
                "polling_role_readiness.sql","polling_lease_schema.sql","polling_leases.sql",
                "polling_projection.sql","event_plan_polling.sql",
            ):
                cursor.execute((Path("dataplane")/filename).read_text())
            cursor.execute(Path("dataplane/event_plan_holds.sql").read_text())
            cursor.execute(Path("dataplane/custom_period_meter.sql").read_text())
            cursor.execute(Path("dataplane/event_plan_outbound_acceptance.sql").read_text())
            cursor.execute(Path("dataplane/event_plan_funded_retention.sql").read_text())
            cursor.execute(Path("dataplane/event_plan_inbound_acceptance.sql").read_text())
            cursor.execute(Path("dataplane/custom_inbound_meter.sql").read_text())
            cursor.execute(Path("dataplane/event_plan_inbound_holds.sql").read_text())
            cursor.execute(Path("dataplane/custom_held_meter.sql").read_text())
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

        with patch("apps.billing.event_plan_free.free_period_runtime_ready",return_value=True):
            free_period=activate_free_period(
                workspace_id=workspace,target_id=target,
                runtime_manifest_digest=self.policy.runtime_manifest_digest,
            )
        self.assertIsNone(free_period.sealed_at)
        # Seed an actual exhausted versioned Free calendar via its exact
        # owner-only synthetic meter (not a forged counter write). 49,998 plus one actual
        # funded HTTPS event leaves one credit; the two-unit real TLS hold cannot be funded.
        with connection.cursor() as cursor:
            cursor.execute("SELECT lot_id FROM hookstride_data.event_plan_meter_lots "
                           "WHERE free_period_id=%s",(free_period.pk,))
            free_lot=cursor.fetchone()[0]
            for index in range(12500):
                if index%500==0:
                    cursor.execute("UPDATE hookstride_data.event_plan_meter_lots "
                                   "SET authority_until=clock_timestamp()+interval '100 seconds' "
                                   "WHERE lot_id=%s",(free_lot,))
                measured=262144 if index<12499 else 65537
                cursor.execute(
                    "SELECT * FROM hookstride_data.event_plan_meter_debit(%s,%s,%s,%s,"
                    "'outbound',%s,%s)",
                    (workspace,target,project,uuid4(),measured,hashlib.sha256(str(index).encode()).hexdigest()),
                )
                self.assertEqual(cursor.fetchone(),
                                 ("payload-64kib-v1",4 if index<12499 else 2,False))
            cursor.execute("SELECT consumed FROM hookstride_data.event_plan_meter_lots "
                           "WHERE lot_id=%s",
                           (free_lot,))
            self.assertEqual(cursor.fetchone()[0],49998)
        Endpoint.objects.create(pk=destination,project=self.project,name="Free held fixture",
                                url="https://example.invalid/free-held")
        hold_runner=os.environ["HOOKSTRIDE_VERSIONED_OUTBOUND_TEST_BINARY"]
        hold_worker_login="event_plan_hold_worker_fixture"
        with connection.cursor() as cursor:
            cursor.execute("INSERT INTO hookstride_data.api_keys(digest,project_id,scopes) "
                           "VALUES(%s,%s,ARRAY['events:write'])",
                           (hashlib.sha256(b"whrk_synthetic_event_plan_write").digest(),project))
            cursor.execute("CREATE ROLE event_plan_outbound_fixture LOGIN NOINHERIT "
                           "PASSWORD 'synthetic-event-plan-outbound'")
            cursor.execute("GRANT USAGE ON SCHEMA hookstride_data TO event_plan_outbound_fixture")
            cursor.execute("GRANT EXECUTE ON FUNCTION hookstride_data.event_plan_accept_outbound"
                           "(bytea,text,text,text,jsonb,uuid,boolean) "
                           "TO event_plan_outbound_fixture")
            cursor.execute("INSERT INTO hookstride_data.event_plan_outbound_runtime "
                           "VALUES(true,'event_plan_outbound_fixture'::regrole::oid,%s,%s,"
                           "clock_timestamp()+interval '100 seconds')",
                           (target,self.policy.runtime_manifest_digest))
            cursor.execute("CREATE ROLE event_plan_hold_worker_fixture LOGIN NOINHERIT "
                           "PASSWORD 'synthetic-custom-hold-worker'")
            cursor.execute("GRANT USAGE ON SCHEMA hookstride_data "
                           "TO event_plan_hold_worker_fixture")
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
            cursor.execute("INSERT INTO hookstride_data.event_plan_hold_runtime "
                           "VALUES(true,%s,'event_plan_hold_worker_fixture'::regrole::oid,%s,"
                           "clock_timestamp()-interval '1 second',"
                           "clock_timestamp()+interval '10 minutes')",
                           (target,self.policy.runtime_manifest_digest))
        hold_writer_dsn=make_conninfo(
            host=cfg["HOST"],port=cfg["PORT"],dbname=cfg["NAME"],user="event_plan_outbound_fixture",
            password="synthetic-event-plan-outbound",sslmode="disable",
        )
        hold_worker_dsn=make_conninfo(
            host=cfg["HOST"],port=cfg["PORT"],dbname=cfg["NAME"],user=hold_worker_login,
            password="synthetic-custom-hold-worker",sslmode="disable",
        )
        with psycopg.connect(hold_worker_dsn,autocommit=True) as worker_conn:
            worker_conn.execute("SELECT hookstride_data.event_plan_hold_heartbeat(%s,%s)",
                                (target,self.policy.runtime_manifest_digest))
        held_result=subprocess.run(
            [hold_runner,"-test.run","^TestVersionedOutboundRestrictedHTTPS$","-test.v"],
            timeout=50,check=False,capture_output=True,text=True,
            env={
                "PATH":os.defpath,"RUNNER_ENVIRONMENT":"github-hosted",
                "HOOKSTRIDE_VERSIONED_OUTBOUND_TEST_DSN":hold_writer_dsn,
                "HOOKSTRIDE_VERSIONED_OUTBOUND_FIRST":str(destination),
                "HOOKSTRIDE_VERSIONED_OUTBOUND_SECOND":str(uuid4()),
                "HOOKSTRIDE_VERSIONED_OUTBOUND_FOREIGN":str(uuid4()),
                "HOOKSTRIDE_VERSIONED_OUTBOUND_MODE":"custom-pretransition-hold",
            },
        )
        self.assertEqual(held_result.returncode,0,held_result.stdout[-4000:])
        self.assertIn("--- PASS: TestVersionedOutboundRestrictedHTTPS",held_result.stdout)
        with connection.cursor() as cursor:
            cursor.execute("SELECT e.id FROM hookstride_data.events e "
                           "JOIN hookstride_data.event_plan_funded_retention f ON f.event_id=e.id "
                           "WHERE e.project_id=%s AND e.idempotency_key='custom-prior-funded'",
                           (project,))
            prior_event=cursor.fetchone()[0]
            cursor.execute("SELECT consumed FROM hookstride_data.event_plan_meter_lots "
                           "WHERE lot_id=%s",(free_lot,))
            self.assertEqual(cursor.fetchone()[0],49999)
            cursor.execute("SELECT h.id,i.event_id,i.raw_bytes,h.state "
                           "FROM hookstride_data.event_plan_holds h "
                           "JOIN hookstride_data.event_plan_hold_items i "
                           "ON i.hold_id=h.id WHERE h.receipt_key='custom-free-held'")
            prior_hold,prior_held_event,held_bytes,held_state=cursor.fetchone()
            self.assertEqual((held_bytes,held_state),(65537,"held"))
            cursor.execute("SELECT count(*) FROM hookstride_data.delivery_outbox WHERE event_id=%s",
                           (prior_held_event,))
            self.assertEqual(cursor.fetchone()[0],0)
            cursor.execute("SELECT count(*) FROM hookstride_data.event_plan_meter_receipts "
                           "WHERE receipt_id=%s",(prior_held_event,))
            self.assertEqual(cursor.fetchone()[0],0)
            cursor.execute("DELETE FROM hookstride_data.event_plan_outbound_runtime "
                           "WHERE singleton")
            cursor.execute("DROP OWNED BY event_plan_outbound_fixture")
            cursor.execute("DROP ROLE event_plan_outbound_fixture")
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
        # A direct source-only Free seal must roll back at COMMIT even
        # though the exact pending Custom payment and preparation exist.
        with (self.assertRaises(DatabaseError),transaction.atomic(),
              connection.cursor() as cursor):
            seal_free_for_custom(cursor,workspace,target,period.pk)
        free_period.refresh_from_db()
        self.assertIsNone(free_period.sealed_at)
        with patch("apps.billing.custom_runtime.activation_runtime_ready", return_value=True):
            activate_paid_custom_period(workspace_id=workspace, period_id=period.pk)
        period.refresh_from_db()
        free_period.refresh_from_db()
        self.assertEqual(free_period.seal_reason,"custom_transfer")
        self.assertEqual(free_period.consumed,49999)
        self.assertLessEqual(free_period.sealed_at,period.starts_at)
        with connection.cursor() as cursor:
            cursor.execute("SELECT count(*) FROM public.billing_eventplanfreecustomtransition "
                           "WHERE free_period_id=%s AND custom_period_id=%s",
                           (free_period.pk,period.pk))
            self.assertEqual(cursor.fetchone()[0],1)
        with psycopg.connect(hold_worker_dsn,autocommit=True) as worker_conn:
            worker_conn.execute("SELECT hookstride_data.event_plan_hold_heartbeat(%s,%s)",
                                (target,self.policy.runtime_manifest_digest))
            with self.assertRaises(psycopg.Error):
                worker_conn.execute("SELECT hookstride_data.process_event_plan_hold(%s,%s,true)",
                                    (uuid4(),prior_hold))
            for _ in range(2):
                self.assertEqual(worker_conn.execute(
                    "SELECT hookstride_data.process_event_plan_hold(%s,%s,true)",
                    (project,prior_hold),
                ).fetchone(),("released",))
        with connection.cursor() as cursor:
            cursor.execute("SELECT f.charged_units,f.hold_id,e.status,"
                           "EXISTS(SELECT FROM hookstride_data.delivery_outbox o "
                           "WHERE o.event_id=e.id) "
                           "FROM hookstride_data.custom_funded_events f "
                           "JOIN hookstride_data.events e ON e.id=f.event_id WHERE e.id=%s",
                           (prior_held_event,))
            self.assertEqual(cursor.fetchone(),(2,prior_hold,"pending",True))
            cursor.execute("SELECT consumed FROM hookstride_data.event_plan_meter_lots "
                           "WHERE lot_id=%s",
                           (free_lot,))
            self.assertEqual(cursor.fetchone()[0],49999)
            cursor.execute("DELETE FROM hookstride_data.event_plan_hold_runtime WHERE singleton")
            cursor.execute("DROP OWNED BY event_plan_hold_worker_fixture")
            cursor.execute("DROP ROLE event_plan_hold_worker_fixture")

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
        self.assertEqual(consumed(),14)
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT count(*),sum(charged_units),min(retention_days),"
                "max(delivery_capacity_per_second) FROM hookstride_data.custom_funded_events",
            )
            self.assertEqual(cursor.fetchone(), (7,14,120,100))
        event,key,fingerprint,size,units=accepted[0]
        for params in ((event,key,bytes(32),size,project),(event,key,fingerprint,size,uuid4()),
                       (uuid4(),key,fingerprint,size,project)):
            with (self.assertRaises(DatabaseError), transaction.atomic(),
                  connection.cursor() as cursor):
                debit(cursor,*params)
        self.assertEqual(consumed(),14)
        bad_event,bad_key,bad_fingerprint=uuid4(),str(uuid4()),os.urandom(32)
        with self.assertRaises(RuntimeError), transaction.atomic(), connection.cursor() as cursor:
            create_accepted(cursor,bad_event,bad_key,bad_fingerprint)
            create_witness(cursor,bad_event,bad_key,bad_fingerprint,65537)
            self.assertEqual(debit(cursor,bad_event,bad_key,bad_fingerprint,65537),2)
            raise RuntimeError("synthetic acceptance transaction failed")
        self.assertEqual(consumed(),14)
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
        # Remove only the deliberately committed synthetic orphan after
        # proving refusal. It is not an accepted paid event and must not
        # enter the later restricted worker rate sample.
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute("DELETE FROM hookstride_data.delivery_outbox WHERE event_id=%s",
                           (orphan,))
            cursor.execute("DELETE FROM hookstride_data.acceptance_receipts "
                           "WHERE project_id=%s AND scope=%s AND idempotency_key=%s",
                           (project,str(destination),orphan_key))
            cursor.execute("DELETE FROM hookstride_data.events WHERE id=%s", (orphan,))
        self.assertEqual(consumed(),14)
        with self.assertRaises(DatabaseError), transaction.atomic(), connection.cursor() as cursor:
            cursor.execute("UPDATE hookstride_data.custom_period_grants SET consumed=consumed+1 "
                           "WHERE period_id=%s", (period.pk,))
        self.assertEqual(consumed(),14)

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
        self.assertEqual(consumed(),14)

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
        self.assertEqual(consumed(),14)
        with (self.assertRaises(DatabaseError) as expired, transaction.atomic(),
              connection.cursor() as cursor):
            cursor.execute("UPDATE hookstride_data.projects SET config_expires_at="
                           "clock_timestamp()+interval '200 milliseconds' WHERE id=%s", (project,))
            create_accepted(cursor,bad_event,bad_key,bad_fingerprint)
            create_witness(cursor,bad_event,bad_key,bad_fingerprint,1)
            sleep(0.3)
            debit(cursor,bad_event,bad_key,bad_fingerprint,1)
        self.assertEqual(expired.exception.__cause__.sqlstate,"HSB02")
        self.assertEqual(consumed(),14)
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
                ("write",["events:write"],False),("read",["events:read"],False),
                ("revoked",["events:write"],True),("replay",["events:replay"],False),
                ("replay_read",["events:read","events:replay"],False),
            ):
                api_digest=hashlib.sha256(f"whrk_synthetic_event_plan_{name}".encode()).digest()
                cursor.execute(
                    """INSERT INTO hookstride_data.api_keys(digest,project_id,scopes,revoked_at)
                       VALUES(%s,%s,%s::text[],CASE WHEN %s THEN clock_timestamp() END)
                       ON CONFLICT(digest) DO NOTHING""",
                    (api_digest,project,scope,revoked),
                )
            cursor.execute("CREATE ROLE event_plan_outbound_fixture LOGIN NOINHERIT "
                           "PASSWORD 'synthetic-event-plan-outbound'")
            cursor.execute("GRANT USAGE ON SCHEMA hookstride_data TO event_plan_outbound_fixture")
            cursor.execute("GRANT EXECUTE ON FUNCTION hookstride_data.event_plan_accept_outbound"
                           "(bytea,text,text,text,jsonb,uuid,boolean) "
                           "TO event_plan_outbound_fixture")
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

        replay_source=None
        foreign_event=uuid4()
        def invoke(mode, selected_second=second):
            result=subprocess.run(
                [runner,"-test.run","^TestVersionedOutboundRestrictedHTTPS$","-test.v"],
                timeout=50,check=False,capture_output=True,text=True,
                env={
                    "PATH":os.defpath,"RUNNER_ENVIRONMENT":"github-hosted",
                    "HOOKSTRIDE_VERSIONED_OUTBOUND_TEST_DSN":runtime_dsn,
                    "HOOKSTRIDE_VERSIONED_OUTBOUND_FIRST":str(destination),
                    "HOOKSTRIDE_VERSIONED_OUTBOUND_SECOND":str(selected_second),
                    "HOOKSTRIDE_VERSIONED_REPLAY_SOURCE":str(replay_source or uuid4()),
                    "HOOKSTRIDE_VERSIONED_REPLAY_FOREIGN_EVENT":str(foreign_event),
                    "HOOKSTRIDE_CUSTOM_HELD_EVENT":str(prior_held_event),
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
        self.assertEqual(consumed(),14)
        with connection.cursor() as cursor:
            cursor.execute("UPDATE hookstride_data.event_plan_outbound_runtime "
                           "SET runtime_manifest_digest=%s",(allocation.runtime_manifest_digest,))
        invoke("custom-held-released")
        self.assertEqual(consumed(),14)
        invoke("custom")
        # two units for original, two fan-out, one no-key, four maximum;
        # concurrent/canonical duplicate, foreign and malformed never debit.
        self.assertEqual(consumed(),23)
        with connection.cursor() as cursor:
            cursor.execute("SELECT count(*) FROM hookstride_data.event_plan_meter_receipts")
            self.assertEqual(cursor.fetchone()[0],12501)
            cursor.execute(
                "SELECT count(*) FROM hookstride_data.versioned_outbound_acceptance_witness",
            )
            self.assertEqual(cursor.fetchone()[0],0)

        invoke("custom-replay-seed")
        with connection.cursor() as cursor:
            cursor.execute("UPDATE hookstride_data.events SET status='delivered' "
                           "WHERE project_id=%s AND idempotency_key='replay-source' RETURNING id",
                           (project,))
            replay_source=cursor.fetchone()[0]
            cursor.execute("DELETE FROM hookstride_data.delivery_outbox WHERE event_id=%s",
                           (replay_source,))
            cursor.execute(
                "INSERT INTO hookstride_data.events"
                "(id,project_id,destination_id,event_type,payload,status) "
                "VALUES(%s,%s,%s,'fixture.foreign',%s::jsonb,'delivered')",
                (foreign_event,foreign_project,foreign,json.dumps({"tenant":"foreign-fixture"})),
            )
        invoke("custom-replay")
        self.assertEqual(consumed(),28)
        with connection.cursor() as cursor:
            cursor.execute("SELECT count(*),sum(charged_units) FROM "
                           "hookstride_data.custom_funded_events "
                           "WHERE acceptance_kind='manual_replay' AND replayed_from=%s",
                           (replay_source,))
            self.assertEqual(cursor.fetchone(),(3,3))
        # Actual Custom polling uses the Team10 baseline independent of
        # configurable project capacity. No fake queue or grant reuse.
        source_epoch=Project.objects.get(pk=project).django_admission_epoch
        self.assertIsNotNone(source_epoch)
        polling_destination=Endpoint.objects.create(
            project=self.project,name="Custom polling fixture",transport="polling",url="",
            auto_replay_epoch=None,auto_replay_preference=False,
        ).pk
        consumer=uuid4()
        poll_key=hashlib.sha256(b"synthetic-custom-poller").digest()
        with connection.cursor() as cursor:
            cursor.execute("ALTER TABLE hookstride_data.destinations "
                           "DROP CONSTRAINT go_destination_http_transport_only")
            cursor.execute("INSERT INTO hookstride_data.destinations(project_id,id,transport) "
                           "VALUES(%s,%s,'polling')",(project,polling_destination))
            cursor.execute("INSERT INTO hookstride_data.polling_streams "
                           "(project_id,destination_id,consumer_group_limit) VALUES(%s,%s,10)",
                           (project,polling_destination))
            cursor.execute("INSERT INTO hookstride_data.polling_consumers "
                           "(project_id,destination_id,id,name) VALUES(%s,%s,%s,'Custom poller')",
                           (project,polling_destination,consumer))
            cursor.execute("INSERT INTO hookstride_data.polling_credentials "
                           "(digest,project_id,destination_id,consumer_id,"
                           "can_read,can_ack,expires_at) "
                           "VALUES(%s,%s,%s,%s,true,true,clock_timestamp()+interval '1 hour')",
                           (poll_key,project,polling_destination,consumer))
            cursor.execute("CREATE ROLE event_plan_polling_fixture LOGIN NOINHERIT "
                           "PASSWORD 'synthetic-custom-polling'")
            cursor.execute("GRANT USAGE ON SCHEMA hookstride_data TO event_plan_polling_fixture")
            for grant in (
                "GRANT EXECUTE ON FUNCTION hookstride_data.polling_lease_runtime_ready(uuid) "
                "TO event_plan_polling_fixture",
                "GRANT EXECUTE ON FUNCTION hookstride_data.poll_runtime_lease_batch"
                "(bytea,uuid,uuid,uuid,integer,integer) TO event_plan_polling_fixture",
                "GRANT EXECUTE ON FUNCTION hookstride_data.poll_runtime_lease_ack"
                "(bytea,uuid,uuid,uuid,uuid,bigint) TO event_plan_polling_fixture",
            ):
                cursor.execute(grant)
        poll_dsn=make_conninfo(host=cfg["HOST"],port=cfg["PORT"],dbname=cfg["NAME"],
                              user="event_plan_polling_fixture",password="synthetic-custom-polling",
                              sslmode="disable")
        with psycopg.connect(poll_dsn,autocommit=True) as poller:
            self.assertEqual(poller.execute("SELECT hookstride_data."
                                            "polling_lease_runtime_ready(%s)",
                                            (target,)).fetchone(),(True,))
        admission,lease=uuid4(),uuid4()
        with connection.cursor() as cursor:
            cursor.execute("UPDATE hookstride_data.projects SET config_generation=1,"
                           "polling_admission_epoch=%s,polling_lease_epoch=%s WHERE id=%s",
                           (admission,lease,project))
            cursor.execute(
                """INSERT INTO hookstride_data.event_plan_polling_projection
                   (project_id,workspace_id,target_id,custom_period_id,runtime_manifest_digest,
                    config_generation,source_fence_epoch,admission_epoch,lease_epoch,
                    runtime_login_oid,group_limit,expires_at)
                   VALUES(%s,%s,%s,%s,%s,1,%s,%s,%s,'event_plan_polling_fixture'::regrole::oid,
                          10,clock_timestamp()+interval '90 seconds')""",
                (project,workspace,target,period.pk,allocation.runtime_manifest_digest,
                 source_epoch,admission,lease),
            )
        invoke("custom-polling",selected_second=polling_destination)
        self.assertEqual(consumed(),30)
        with psycopg.connect(poll_dsn,autocommit=True) as poller:
            receipt=poller.execute(
                "SELECT * FROM hookstride_data.poll_runtime_lease_batch(%s,%s,%s,%s,10,262144)",
                (poll_key,project,polling_destination,consumer),
            ).fetchall()
            self.assertEqual(len(receipt),1)
            position,polled_event,*_,lease_id,expiry=receipt[0]
            poller.execute(
                "SELECT hookstride_data.poll_runtime_lease_ack(%s,%s,%s,%s,%s,%s)",
                (poll_key,project,polling_destination,consumer,lease_id,position),
            )
        self.assertEqual(consumed(),30)
        with connection.cursor() as cursor:
            cursor.execute("SELECT queue_kind,charged_units FROM "
                           "hookstride_data.custom_funded_events "
                           "WHERE event_id=%s",(polled_event,))
            self.assertEqual(cursor.fetchone(),("polling",2))
        inbound_invoke,inbound_source=self._run_restricted_inbound(
            target,period.pk,allocation.runtime_manifest_digest,polling_destination,12501,
        )
        self.assertEqual(consumed(),33)
        with psycopg.connect(poll_dsn,autocommit=True) as poller:
            receipt=poller.execute(
                "SELECT * FROM hookstride_data.poll_runtime_lease_batch(%s,%s,%s,%s,10,262144)",
                (poll_key,project,polling_destination,consumer),
            ).fetchall()
            self.assertEqual(len(receipt),1)
            position,polled_inbound,*_,lease_id,expiry=receipt[0]
            poller.execute(
                "SELECT hookstride_data.poll_runtime_lease_ack(%s,%s,%s,%s,%s,%s)",
                (poll_key,project,polling_destination,consumer,lease_id,position),
            )
        self.assertEqual(consumed(),33)
        with connection.cursor() as cursor:
            cursor.execute("SELECT m.queue_kind,r.charged_units "
                           "FROM hookstride_data.custom_inbound_funded_deliveries m "
                           "JOIN hookstride_data.custom_funded_inbound_receipts r "
                           "ON r.receipt_id=m.receipt_id WHERE m.event_id=%s",(polled_inbound,))
            self.assertEqual(cursor.fetchone(),("polling",2))
            cursor.execute("DROP OWNED BY event_plan_polling_fixture")
            cursor.execute("DROP ROLE event_plan_polling_fixture")

        with psycopg.connect(dsn) as competing:
            competing.execute("SELECT id FROM public.billing_customworkspaceperiod "
                              "WHERE id=%s FOR UPDATE",
                              (period.pk,))
            self.assertIsNone(custom_workspace_active_terms(workspace))
            self.assertEqual(custom_workspace_resource_plan(workspace),("unavailable",None))
        self.assertEqual(custom_workspace_resource_plan(workspace),("custom",period.project_limit))
        terms=custom_workspace_active_terms(workspace)
        self.assertFalse(terms["runtime_available"])
        self.assertEqual((terms["consumed_units"],terms["remaining_units"]),
                         (33,period.credit_units-33))
        # Current scope may change without rewriting the immutable activation
        # roster, original payment/project, or any historical funded debit.
        new_project=Project.objects.create(
            account_id=workspace,name="Replacement paid project",slug="replacement-paid",
            django_admission_epoch=uuid4(),
        )
        with self.assertRaises(DatabaseError),transaction.atomic():
            Project.objects.filter(pk=project).update(django_admission_epoch=uuid4())
        self.assertEqual(Project.objects.get(pk=project).django_admission_epoch,source_epoch)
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
                "SELECT * FROM hookstride_data.event_plan_accept_outbound"
                "(%s,%s,%s,%s,%s::jsonb,NULL::uuid,false)",
                (new_key,str(new_destination),"replacement-charge",
                 json.dumps([{"endpoint":str(new_destination),"event_type":"fixture.replacement",
                              "payload":1}]),json.dumps({str(new_destination):"1"})),
            ).fetchone()
            self.assertFalse(accepted[1])
        self.assertEqual(consumed(),34)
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
                    "(%s,%s,%s,%s,%s::jsonb,NULL::uuid,false)",
                    (transient_key,str(endpoint),f"churn-{index}",
                     json.dumps([{"endpoint":str(endpoint),"event_type":"fixture.churn","payload":1}]),
                     json.dumps({str(endpoint):"1"})),
                ).fetchone()
                self.assertFalse(row[1])
            Project.objects.filter(pk=transient.pk).update(is_active=False)
        self.assertIsNotNone(refresh_scope())
        compact_usage={
            "kind":"target-project-usage-v1","project_count":52,"consumed":84,
            "period_id":str(period.pk),"target_id":str(target),
        }
        self.assertEqual(consumed(),84)
        with connection.cursor() as cursor:
            cursor.execute("SELECT count(*) FROM hookstride_data.custom_period_project_history "
                           "WHERE period_id=%s",(period.pk,))
            self.assertEqual(cursor.fetchone()[0],52)
            cursor.execute("SELECT count(*) FROM hookstride_data.custom_period_current_projects "
                           "WHERE period_id=%s",(period.pk,))
            self.assertEqual(cursor.fetchone()[0],2)

        # Additional actual accepted events fund the workspace rate test.
        # Real source/target paid witness and immutable adjacent debits create
        # every leaseable event; no synthetic direct ledger insert.
        worker_binary = os.environ.get("HOOKSTRIDE_CUSTOM_WORKER_TEST_BINARY")
        self.assertTrue(worker_binary and Path(worker_binary).is_file())
        for _ in range(105):
            delivery_id,delivery_key,delivery_fingerprint=uuid4(),str(uuid4()),os.urandom(32)
            with transaction.atomic(), connection.cursor() as cursor:
                create_accepted(cursor,delivery_id,delivery_key,delivery_fingerprint)
                create_witness(cursor,delivery_id,delivery_key,delivery_fingerprint,1)
                self.assertEqual(debit(cursor,delivery_id,delivery_key,delivery_fingerprint,1),1)
                consume_witness(cursor,delivery_id)
        expected_funded=189
        self.assertEqual(consumed(),expected_funded)
        worker_login="custom_dispatch_fixture_worker"
        legacy_login="custom_dispatch_fixture_legacy"
        publisher_login="custom_dispatch_fixture_publisher"
        with connection.cursor() as cursor:
            cursor.execute(Path("dataplane/delivery_claim_authority_draft.sql").read_text())
            cursor.execute(Path("dataplane/delivery_retention_authority.sql").read_text())
            cursor.execute(Path("dataplane/custom_delivery_authority.sql").read_text())
            cursor.execute(Path("dataplane/common_versioned_delivery_prune.sql").read_text())
            for login in (worker_login,legacy_login,publisher_login):
                # Constant fixture role names and credentials; no production access.
                cursor.execute(f"CREATE ROLE {login} LOGIN PASSWORD 'synthetic-custom-worker-only'")
                cursor.execute(f"GRANT USAGE ON SCHEMA hookstride_data TO {login}")
            for login in (worker_login,legacy_login):
                cursor.execute(
                    "GRANT SELECT ON hookstride_data.projects,hookstride_data.destinations,"
                    "hookstride_data.destination_delivery,hookstride_data.delivery_outbox,"
                    f"hookstride_data.events TO {login}",
                )
                cursor.execute(
                    "GRANT UPDATE(lease_token,available_at,completed_attempts,"
                           "payload_contract_snapshot)"
                    f" ON hookstride_data.delivery_outbox TO {login}",
                )
                cursor.execute(f"GRANT DELETE ON hookstride_data.delivery_outbox TO {login}")
                cursor.execute(f"GRANT INSERT ON hookstride_data.delivery_attempts TO {login}")
                cursor.execute(f"GRANT UPDATE(status) ON hookstride_data.events TO {login}")
            cursor.execute("GRANT INSERT,SELECT,UPDATE ON hookstride_data.destination_delivery "
                           f"TO {publisher_login}")
            cursor.execute("GRANT EXECUTE ON FUNCTION "
                           "hookstride_data.prune_commissioned_history(uuid)"
                           f" TO {worker_login}")
            cursor.execute("GRANT EXECUTE ON FUNCTION "
                           "hookstride_data.custom_dispatch_authorize(uuid,uuid,uuid,uuid) "
                           f"TO {worker_login}")
            cursor.execute("INSERT INTO hookstride_data.compatible_delivery_logins "
                           "SELECT oid FROM pg_roles WHERE rolname=%s", (worker_login,))
            cursor.execute("UPDATE hookstride_data.projects SET delivery_publisher_login="
                           "%s::regrole::oid WHERE id=%s", (publisher_login,project))
            cursor.execute("SELECT hookstride_data.commission_delivery_claim_login("
                           "%s,%s::name,%s::name)", (project,worker_login,legacy_login))
            cursor.execute("SELECT has_table_privilege(%s,'hookstride_data.custom_dispatch_marks',"
                           "'SELECT,INSERT,UPDATE,DELETE'),"
                           "has_function_privilege(%s,"
                           "'hookstride_data.custom_dispatch_authorize(uuid,uuid,uuid,uuid)','EXECUTE')",
                           (worker_login,legacy_login))
            self.assertEqual(cursor.fetchone(),(False,False))
            cursor.execute("SELECT has_table_privilege(%s,'hookstride_data.event_plan_holds',"
                           "'SELECT,INSERT,UPDATE,DELETE')",(worker_login,))
            self.assertEqual(cursor.fetchone(),(False,))

        def run_actual_worker(
            stopped=False, selected_destination=destination, stopped_event=delivery_id,
        ):
            worker_dsn=make_conninfo(
                host=cfg["HOST"],port=cfg["PORT"],dbname=cfg["NAME"],
                user=worker_login,password="synthetic-custom-worker-only",sslmode="disable",
            )
            result=subprocess.run(
                [worker_binary,"-test.run","^TestActualCustomDispatchWorkerFixture$","-test.v"],
                env={
                    "PATH":os.defpath,
                    "HOOKSTRIDE_CUSTOM_WORKER_TEST_DATABASE_URL":worker_dsn,
                    "HOOKSTRIDE_CUSTOM_WORKER_FIXTURE_ADMIN_URL":dsn,
                    "HOOKSTRIDE_CUSTOM_WORKER_FIXTURE_PROJECT":str(project),
                    "HOOKSTRIDE_CUSTOM_WORKER_FIXTURE_DESTINATION":str(selected_destination),
                    "HOOKSTRIDE_CUSTOM_WORKER_FIXTURE_WORKSPACE":str(workspace),
                    "HOOKSTRIDE_CUSTOM_WORKER_FIXTURE_STOPPED":"1" if stopped else "0",
                    "HOOKSTRIDE_CUSTOM_WORKER_FIXTURE_STOPPED_EVENT":str(stopped_event),
                    "HOOKSTRIDE_CUSTOM_WORKER_FIXTURE_PRIOR_EVENT":str(prior_event),
                },capture_output=True,text=True,timeout=60,check=False,
            )
            self.assertEqual(result.returncode,0,result.stdout[-3000:]+result.stderr[-1000:])
            self.assertIn("--- PASS: TestActualCustomDispatchWorkerFixture",result.stdout)
            self.assertEqual(consumed(),expected_funded)

        with connection.cursor() as cursor:
            # Real paid period selects 100 rather than an older funded rate.
            cursor.execute("SELECT hookstride_data.custom_funded_current_rate(%s,50::smallint)",
                           (workspace,))
            self.assertEqual(cursor.fetchone()[0],100)
            cursor.execute("UPDATE hookstride_data.custom_period_grants SET authority_until=NULL "
                           "WHERE period_id=%s", (period.pk,))
            cursor.execute("SELECT hookstride_data.custom_funded_current_rate(%s,200::smallint)",
                           (workspace,))
            self.assertEqual(cursor.fetchone()[0],50)
            cursor.execute("UPDATE hookstride_data.custom_period_grants SET authority_until="
                           "clock_timestamp()+interval '90 seconds' WHERE period_id=%s",
                           (period.pk,))
        with psycopg.connect(dsn) as competing:
            competing.execute("SELECT id FROM public.billing_customworkspaceperiod "
                              "WHERE id=%s FOR UPDATE", (period.pk,))
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT hookstride_data.custom_funded_current_rate(%s,200::smallint)",
                    (workspace,),
                )
                self.assertEqual(cursor.fetchone()[0],50)
        run_actual_worker()
        # Actual source-authorized mapped contract, restricted HTTPS intake,
        # and subsequent normal worker all share the original paid meter.
        from apps.controlplane.go_delivery_sync import seal_destinations
        from apps.ingress.serializers import EndpointDeliveryContractSerializer

        with override_settings(
            WEBHOOK_SIGNING_KEYS={"fixture":base64.b64encode(b"s"*32).decode()},
            WEBHOOK_SIGNING_ACTIVE_KEY_ID="fixture",
            WEBHOOK_SIGNING_WRITE_MODE="encrypted",
        ):
            mapped_endpoint=Endpoint.objects.create(
                project=self.project,name="Actual mapped delivery",
                url="https://example.com/versioned-mapped-delivery",
                signing_secret="synthetic-versioned-mapped-signing",
            )
            serializer=EndpointDeliveryContractSerializer(data={
                "payload_format":"mapped","auth_mode":"signed",
                "field_map":{"value":"payload.n","kind":"event.type","marker":{"const":"mapped"}},
            })
            serializer.is_valid(raise_exception=True)
            contract=serializer.save(endpoint=mapped_endpoint)
            sealed,_=seal_destinations(
                project,[(mapped_endpoint.pk,mapped_endpoint.url,
                          mapped_endpoint.signing_secret_ciphertext,mapped_endpoint.signing_protocol,
                          mapped_endpoint.standard_signing_secret_ciphertext)],b"d"*32,
                contracts={mapped_endpoint.pk:contract},
            )
        with connection.cursor() as cursor:
            cursor.execute("INSERT INTO hookstride_data.destinations(project_id,id) VALUES(%s,%s)",
                           (project,mapped_endpoint.pk))
            cursor.execute(
                """INSERT INTO hookstride_data.destination_delivery
                   (project_id,destination_id,config,expires_at)
                   VALUES(%s,%s,%s,clock_timestamp()+interval '5 minutes')""",
                (project,mapped_endpoint.pk,dict(sealed)[mapped_endpoint.pk]),
            )
            cursor.execute("UPDATE hookstride_data.event_plan_outbound_runtime "
                           "SET authority_until=clock_timestamp()+interval '90 seconds'")
            cursor.execute("UPDATE hookstride_data.custom_period_grants SET authority_until="
                           "clock_timestamp()+interval '90 seconds' WHERE period_id=%s",
                           (period.pk,))
        mapped_worker_dsn=make_conninfo(
            host=cfg["HOST"],port=cfg["PORT"],dbname=cfg["NAME"],
            user=worker_login,password="synthetic-custom-worker-only",sslmode="disable",
        )
        mapped_result=subprocess.run(
            [worker_binary,"-test.run","^TestActualVersionedMappedDeliveryWorkerFixture$","-test.v"],
            env={
                "PATH":os.defpath,"RUNNER_ENVIRONMENT":"github-hosted",
                "HOOKSTRIDE_TRANSFORM_WRITER_DSN":runtime_dsn,
                "HOOKSTRIDE_TRANSFORM_WORKER_DSN":mapped_worker_dsn,
                "HOOKSTRIDE_TRANSFORM_ADMIN_DSN":dsn,
                "HOOKSTRIDE_TRANSFORM_PROJECT":str(project),
                "HOOKSTRIDE_TRANSFORM_WORKSPACE":str(workspace),
                "HOOKSTRIDE_TRANSFORM_DESTINATION":str(mapped_endpoint.pk),
            },capture_output=True,text=True,timeout=45,check=False,
        )
        self.assertEqual(mapped_result.returncode,0,mapped_result.stdout[-3000:])
        self.assertIn(
            "--- PASS: TestActualVersionedMappedDeliveryWorkerFixture",mapped_result.stdout,
        )
        expected_funded+=2
        self.assertEqual(consumed(),expected_funded)
        # A delayed authority read must not mint a permit after the actual
        # lease expires. The synthetic test replaces only the source-rate
        # helper with a delay; the actual dispatch function stays unchanged.
        with connection.cursor() as cursor:
            cursor.execute("SELECT event_id,destination_id FROM "
                           "hookstride_data.custom_inbound_funded_deliveries "
                           "WHERE queue_kind='http' LIMIT 1")
            delayed_event,delayed_destination=cursor.fetchone()
            delayed_lease=uuid4()
            cursor.execute("SELECT delivery_authority_epoch FROM "
                           "hookstride_data.projects WHERE id=%s",
                           (project,))
            epoch=cursor.fetchone()[0]
            cursor.execute("SELECT pg_get_functiondef("
                           "'hookstride_data.custom_funded_current_rate(uuid,smallint)'::regprocedure)")
            original_rate=cursor.fetchone()[0]
            cursor.execute("ALTER FUNCTION "
                           "hookstride_data.custom_funded_current_rate(uuid,smallint) "
                           "RENAME TO custom_fixture_original_rate")
            cursor.execute(
                "CREATE FUNCTION hookstride_data.custom_funded_current_rate(uuid,smallint) "
                "RETURNS smallint LANGUAGE plpgsql SET search_path=pg_catalog AS $$ "
                "BEGIN PERFORM pg_sleep(2); RETURN "
                "hookstride_data.custom_fixture_original_rate($1,$2); END; $$",
            )
            cursor.execute("REVOKE ALL ON FUNCTION "
                           "hookstride_data.custom_funded_current_rate(uuid,smallint) FROM PUBLIC")
            cursor.execute("UPDATE hookstride_data.events SET status='delivering' WHERE id=%s",
                           (delayed_event,))
            cursor.execute("UPDATE hookstride_data.delivery_outbox SET lease_token=%s,"
                           "available_at=clock_timestamp()+interval '1 second' WHERE event_id=%s",
                           (delayed_lease,delayed_event))
        try:
            worker_dsn=make_conninfo(
                host=cfg["HOST"],port=cfg["PORT"],dbname=cfg["NAME"],
                user=worker_login,password="synthetic-custom-worker-only",sslmode="disable",
            )
            with psycopg.connect(worker_dsn) as worker_conn:
                worker_conn.execute("SELECT set_config('hookstride.delivery_epoch',%s,false)",
                                    (str(epoch),))
                with self.assertRaises(psycopg.errors.InsufficientPrivilege) as expired:
                    worker_conn.execute("SELECT hookstride_data.custom_dispatch_authorize"
                                        "(%s,%s,%s,%s)",
                                        (project,delayed_destination,delayed_event,delayed_lease))
                self.assertIn("expired during authority check",str(expired.exception))
                worker_conn.rollback()
        finally:
            with connection.cursor() as cursor:
                cursor.execute("DROP FUNCTION "
                               "hookstride_data.custom_funded_current_rate(uuid,smallint)")
                cursor.execute("ALTER FUNCTION "
                               "hookstride_data.custom_fixture_original_rate(uuid,smallint) "
                               "RENAME TO custom_funded_current_rate")
                cursor.execute(original_rate)
                cursor.execute("SELECT count(*) FROM hookstride_data.custom_dispatch_marks "
                               "WHERE lease_token=%s",(delayed_lease,))
                self.assertEqual(cursor.fetchone()[0],0)
                cursor.execute("UPDATE hookstride_data.delivery_outbox SET lease_token=NULL,"
                               "available_at=clock_timestamp() WHERE event_id=%s",(delayed_event,))
                cursor.execute("UPDATE hookstride_data.events SET status='pending' WHERE id=%s",
                               (delayed_event,))
        with transaction.atomic(),connection.cursor() as cursor:
            cursor.execute("SET LOCAL TIME ZONE 'America/New_York'")
            cursor.execute(
                "SELECT hookstride_data.custom_retention_elapsed("
                "'2026-03-07 12:00:00+00'::timestamptz,'2026-03-07 12:00:00+00'::timestamptz,"
                "7,'2026-03-14 11:30:00+00'::timestamptz),"
                "hookstride_data.custom_retention_elapsed("
                "'2026-03-07 12:00:00+00'::timestamptz,'2026-03-07 12:00:00+00'::timestamptz,"
                "7,'2026-03-14 12:00:01+00'::timestamptz)",
            )
            self.assertEqual(cursor.fetchone(),(False,True))



        compact_usage["consumed"]=expected_funded
        # Current source stop blocks new debit although funded receipt survives.
        with transaction.atomic():
            policy=period.quote.policy
            policy.revoked_at=timezone.now()
            policy.save(update_fields=["revoked_at"])
            self.assertIsNone(custom_workspace_active_terms(workspace))
            self.assertEqual(custom_workspace_resource_plan(workspace),("unavailable",None))
            transaction.set_rollback(True)
        request_custom_seal(workspace_id=workspace, period_id=period.pk)
        self.assertIsNone(custom_workspace_active_terms(workspace))
        self.assertEqual(custom_workspace_resource_plan(workspace),("unavailable",None))
        with (self.assertRaises(DatabaseError) as denied, transaction.atomic(),
              connection.cursor() as cursor):
            create_accepted(cursor,bad_event,bad_key,bad_fingerprint)
            create_witness(cursor,bad_event,bad_key,bad_fingerprint,1)
            debit(cursor,bad_event,bad_key,bad_fingerprint,1)
        self.assertEqual(denied.exception.__cause__.sqlstate,"HSB02")
        self.assertEqual(consumed(),expected_funded)
        with connection.cursor() as cursor:
            self.assertEqual(debit(cursor,event,key,fingerprint,size),units)
        invoke("custom-stop")
        self.assertEqual(consumed(),expected_funded)
        run_actual_worker(stopped=True)
        with connection.cursor() as cursor:
            cursor.execute("SELECT event_id,destination_id "
                           "FROM hookstride_data.custom_inbound_funded_deliveries "
                           "WHERE queue_kind='http'")
            inbound_event,inbound_destination=cursor.fetchone()
        run_actual_worker(stopped=True,selected_destination=inbound_destination,
                          stopped_event=inbound_event)
        for funded_identity in (inbound_event,polled_event,polled_inbound):
            with (self.assertRaises(DatabaseError),transaction.atomic(),
                  connection.cursor() as cursor):
                cursor.execute("DELETE FROM hookstride_data.events WHERE id=%s",(funded_identity,))
        self.assertEqual(consumed(),expected_funded)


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
        self.assertEqual(allocation.consumed,expected_funded)
        self.assertEqual(allocation.project_usage,compact_usage)
        self.assertIsNotNone(allocation.reconciled_at)
        # A source stop alone cannot make a still-paid period Free. The
        # exact historical witness can recognize this same settled source
        # only after the purchased term's expiry; production always passes
        # the database's actual clock, never a caller-supplied timestamp.
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT public.hookstride_free_custom_history_closed(%s,%s,clock_timestamp())",
                (workspace,target),
            )
            self.assertEqual(cursor.fetchone(),(False,))
            cursor.execute(
                "SELECT public.hookstride_free_custom_history_closed(%s,%s,%s)",
                (workspace,target,period.ends_at+timedelta(seconds=1)),
            )
            self.assertEqual(cursor.fetchone(),(True,))
            cursor.execute(
                "SELECT public.hookstride_free_custom_history_closed(%s,%s,%s)",
                (workspace,uuid4(),period.ends_at+timedelta(seconds=1)),
            )
            self.assertEqual(cursor.fetchone(),(False,))
        with connection.cursor() as cursor:
            cursor.execute("SELECT sealed_at,authority_until,consumed "
                           "FROM hookstride_data.custom_period_grants WHERE period_id=%s",
                           (period.pk,))
            self.assertEqual(cursor.fetchone(),(allocation.sealed_at,None,expected_funded))

        with self.assertRaises(DatabaseError),transaction.atomic(),connection.cursor() as cursor:
            cursor.execute("DELETE FROM public.billing_customgoperiodallocation WHERE period_id=%s",
                           (period.pk,))
        allocation.refresh_from_db()
        self.assertEqual(allocation.consumed,expected_funded)

        with connection.cursor() as cursor:
            for table,key,value in (
                ("event_plan_inbound_runtime","singleton",True),
                ("event_plan_inbound_source_projection","source_id",inbound_source),
                ("inbound_source_configs","id",inbound_source),
                ("managed_inbound_authority","project_id",project),
            ):
                field="authority_until" if table=="event_plan_inbound_runtime" else "expires_at"
                cursor.execute(f"UPDATE hookstride_data.{table} SET {field}="
                               f"clock_timestamp()+interval '90 seconds' WHERE {key}=%s",(value,))
        inbound_invoke("custom-sealed-duplicate")
        self.assertEqual(consumed(),expected_funded)
        with connection.cursor() as cursor:
            cursor.execute("DROP OWNED BY event_plan_inbound_fixture")
            cursor.execute("DROP ROLE event_plan_inbound_fixture")
