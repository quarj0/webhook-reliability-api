"""Actual disposable same-database authority installation; never deploys or commissions."""

import json
import os
import subprocess
from io import StringIO
from pathlib import Path
from unittest import skipUnless

from django.core.management import call_command
from django.db import connection, transaction
from django.test import TransactionTestCase
from psycopg.conninfo import make_conninfo

from apps.billing.operational_readiness import REQUIRED_COMPONENTS
from apps.billing.runtime_install_manifest import SQL_ORDER, atomic_sql, dormant_schema_digest

ROOT = Path(__file__).resolve().parents[1]
@skipUnless(os.environ.get("HOOKSTRIDE_TEST_EVENT_PLAN_METER") == "1", "Disposable real PG only")
class VersionedBillingCompleteSchemaInstallTests(TransactionTestCase):
    def setUp(self):
        super().setUp()
        cfg = connection.settings_dict
        self.assertEqual(os.environ.get("RUNNER_ENVIRONMENT"), "github-hosted")
        self.assertEqual(cfg["HOST"], "127.0.0.1")
        self.assertEqual(int(cfg["PORT"]), 55432)
        self.assertTrue(cfg["NAME"].startswith("test_hookstride_ci"))
        with connection.cursor() as cursor:
            cursor.execute("SELECT current_database(),inet_server_port()")
            actual, port = cursor.fetchone()
            self.assertEqual(actual, cfg["NAME"])
            self.assertEqual(port, 5432)  # exact disposable container port, host mapped to 55432
            cursor.execute("DROP SCHEMA IF EXISTS hookstride_data CASCADE")
        binary = Path(os.environ["HOOKSTRIDE_EVENT_PLAN_TEST_GO_BINARY"])
        self.assertTrue(binary.is_file())
        dsn = make_conninfo(
            host=cfg["HOST"], port=cfg["PORT"], dbname=cfg["NAME"],
            user=cfg["USER"], password=cfg["PASSWORD"], sslmode="disable",
        )
        subprocess.run(
            [str(binary), "init-schema"], check=True, timeout=30, capture_output=True,
            env={"HOOKSTRIDE_DATA_PLANE_DATABASE_URL": dsn, "PATH": os.defpath},
        )

    def tearDown(self):
        with connection.cursor() as cursor:
            cursor.execute("SELECT current_database()")
            if (
                cursor.fetchone()[0].startswith("test_hookstride_ci")
                and connection.settings_dict["HOST"] == "127.0.0.1"
                and os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted"
            ):
                cursor.execute("DROP SCHEMA IF EXISTS hookstride_data CASCADE")
        super().tearDown()

    def inventory(self):
        with connection.cursor() as cursor:
            cursor.execute("""
                SELECT 'relation',c.relname FROM pg_class c
                  JOIN pg_namespace n ON n.oid=c.relnamespace
                  WHERE n.nspname='hookstride_data'
                UNION ALL
                SELECT 'function',p.proname||'('||pg_get_function_identity_arguments(p.oid)||')'
                    ||':'||md5(pg_get_functiondef(p.oid))
                  FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
                  WHERE n.nspname='hookstride_data' AND p.prokind IN('f','p')
                UNION ALL
                SELECT 'column',c.relname||'.'||a.attname||':'||
                    format_type(a.atttypid,a.atttypmod)||':'||a.attnotnull::text
                  FROM pg_attribute a JOIN pg_class c ON c.oid=a.attrelid
                  JOIN pg_namespace n ON n.oid=c.relnamespace
                  WHERE n.nspname='hookstride_data' AND a.attnum>0 AND NOT a.attisdropped
                UNION ALL
                SELECT 'constraint',c.conname||':'||pg_get_constraintdef(c.oid)
                  FROM pg_constraint c JOIN pg_namespace n ON n.oid=c.connamespace
                  WHERE n.nspname='hookstride_data'
                ORDER BY 1,2
            """)
            return cursor.fetchall()

    def test_actual_complete_dormant_schema_single_transaction(self):
        baseline = self.inventory()
        out = StringIO()
        call_command(
            "render_versioned_billing_qa_contract",
            expected_manifest=dormant_schema_digest(),stdout=out,
        )
        contract = json.loads(out.getvalue())
        self.assertTrue(contract["review_only"])
        self.assertFalse(contract["paid_activation"])
        self.assertEqual(contract["runtime_manifest_digest"],dormant_schema_digest())
        self.assertEqual([entry["path"] for entry in contract["ordered_sql"]],list(SQL_ORDER))
        self.assertEqual(
            {row["kind"] for row in contract["roles"]} | set(contract["separate_current_evidence"]),
            REQUIRED_COMPONENTS,
        )
        self.assertEqual(self.inventory(),baseline)
        with transaction.atomic(durable=True), connection.cursor() as cursor:
            for path in SQL_ORDER[:3]:
                cursor.execute(atomic_sql(path))
            transaction.set_rollback(True)
        self.assertEqual(self.inventory(), baseline)
        self.assertEqual(len(SQL_ORDER), len(set(SQL_ORDER)))
        self.assertRegex(dormant_schema_digest(), r"^[a-f0-9]{64}$")
        with transaction.atomic(durable=True), connection.cursor() as cursor:
            cursor.execute("SELECT pg_current_xact_id()")
            xid = cursor.fetchone()[0]
            for path in SQL_ORDER:
                cursor.execute(atomic_sql(path))
                cursor.execute("SELECT pg_current_xact_id()")
                self.assertEqual(cursor.fetchone()[0], xid, path)
            cursor.execute("SELECT hookstride_data.versioned_billing_connection_pins_private()")
            self.assertEqual(cursor.fetchone(), (True,))
            cursor.execute("SELECT hookstride_data.versioned_hold_worker_normal_contract()")
            self.assertEqual(cursor.fetchone(), (True,))
            for relation in (
                "versioned_billing_connection_pin", "versioned_billing_role_commission",
                "versioned_billing_service_observation",
                "versioned_billing_router_runtime", "event_plan_outbound_runtime",
                "event_plan_inbound_runtime", "event_plan_scope_publisher_runtime",
                "custom_scope_publisher_runtime", "event_plan_meter_lots", "custom_period_grants",
                "versioned_hold_expiry_notice", "event_plan_hold_runtime",
                "versioned_mtls_inbound_binding", "versioned_paid_configuration_witness",
                "versioned_paid_configuration_receipts", "versioned_paid_owner_projection_witness",
                "versioned_bearer_proof_runtime", "versioned_bearer_receipt_origins",
                "versioned_bearer_edge_nonces", "versioned_bearer_source_profiles",
                "versioned_bearer_projection_proofs",
            ):
                cursor.execute(f"SELECT count(*) FROM hookstride_data.{relation}")
                self.assertEqual(cursor.fetchone(), (0,), relation)
            cursor.execute("""
                SELECT pg_get_constraintdef(oid) FROM pg_constraint
                WHERE conname='versioned_billing_role_commission_kind_check'
                  AND conrelid='hookstride_data.versioned_billing_role_commission'::regclass
            """)
            definition = cursor.fetchone()[0]
            for kind in (
                "outbound", "inbound", "event_scope", "custom_scope", "replay_worker",
                "replay_publisher", "polling_runtime", "polling_publisher", "polling_control",
                "inbound_scope", "mtls_publisher", "mtls_inbound_publisher",
                "mtls_listener", "mtls_writer", "hold_worker",
                "private_control_listener", "private_control_writer",
            ):
                self.assertIn("'" + kind + "'", definition)
        self.assertGreater(len(self.inventory()), len(baseline))
        # A schema is not an operational lease or financial authority.
        from apps.billing.custom_runtime import checkout_runtime_ready as custom_ready
        from apps.billing.event_plan_free import free_period_runtime_ready
        from apps.billing.event_plan_runtime import checkout_runtime_ready as event_ready
        from apps.billing.models import (
            CustomWorkspacePeriod,
            EventPlanFreePeriod,
            EventPlanPurchase,
        )

        self.assertFalse(EventPlanPurchase.objects.exists())
        self.assertFalse(CustomWorkspacePeriod.objects.exists())
        self.assertFalse(EventPlanFreePeriod.objects.exists())
        self.assertFalse(custom_ready(None, None, None))
        self.assertFalse(event_ready(None, None, None))
        self.assertFalse(free_period_runtime_ready(None, None, dormant_schema_digest()))
        self._exercise_actual_full_runtime_and_synthetic_paid_checkouts()

    def _exercise_actual_full_runtime_and_synthetic_paid_checkouts(self):
        import base64

        from django.test import override_settings

        from tests.versioned_billing_qa_fixture import FullBillingQA

        # Reuse the exact committed schema from the preceding installation assertion.
        manifest=dormant_schema_digest()
        with override_settings(
            SECRET_KEY="synthetic-full-qa-signing-root-"+"x"*64,
            WEBHOOK_INGRESS_ENCRYPTION_KEY=base64.urlsafe_b64encode(b"k"*32).decode(),
            WEBHOOK_INGRESS_ENABLED=True,
            PAYSTACK_SECRET_KEY="sk_test_synthetic_full_qa_123456789",
            PAYSTACK_WEBHOOK_SECRET="",
            HOOKSTRIDE_BILLING_RESERVATIONS_PAUSED=False,
            HOOKSTRIDE_FRONTEND_ORIGIN="https://dashboard.example.invalid",
        ):
            qa=FullBillingQA(self,manifest)
            self._exercise_bearer_receipt_proof(qa)
            self._exercise_bearer_projection_preparation(qa)
            cases=(
                ("flex",{"plan":"flex","event_units":25000},500,451234),
                ("team",{"plan":"team","event_units":250000},3500,451235),
                ("custom",{
                    "plan":"custom","event_units":3000000,"workspace_projects":15,
                    "retention_days":120,"delivery_capacity_per_second":100,
                },21250,451236),
            )
            for plan,selection,usd_cents,provider_id in cases:
                self._exercise_full_paid_family(
                    qa,manifest,plan,selection,usd_cents,provider_id,
                )
            self._exercise_bearer_atomic_admission(qa,manifest)


    def _exercise_bearer_atomic_admission(self,qa,manifest):
        import base64
        from uuid import uuid4

        from django.db import DatabaseError
        from django.test import override_settings
        from psycopg import Error, connect

        from apps.billing.models import EventPlanFreePeriod
        from apps.controlplane.go_versioned_project_commission import (
            _prepare_versioned_workspace_configuration_locked,
            bootstrap_pristine_versioned_free,
        )
        from apps.controlplane.passwordless import verified_user
        from apps.ingress.models import EventRoute, IncomingSource
        from apps.webhooks.models import Endpoint
        from tests.project_fixtures import create_test_project
        from tests.versioned_billing_qa_fixture import PASSWORD

        # Move only the disposable proof pin from the historical-bind test
        # role to the distinct actual admission role. No live role/grant.
        login = "billing_full_qa_bearer_admission"
        profile = "e"*64
        admission_signature = (
            "versioned_bearer_accept_inbound("
            "uuid,uuid,uuid,bytea,text,text,text,text,text[],uuid,bytea,timestamptz,text,text)"
        )
        historical_signature = (
            "versioned_bearer_bind_receipt("
            "uuid,uuid,uuid,bytea,text,text,text,text,uuid,boolean,uuid,bytea,"
            "timestamptz,text,text)"
        )
        with connection.cursor() as cursor:
            cursor.execute(
                f"REVOKE EXECUTE ON FUNCTION hookstride_data.{historical_signature} "
                "FROM billing_full_qa_bearer_proof",
            )
            cursor.execute(
                "DELETE FROM hookstride_data.versioned_bearer_proof_runtime WHERE singleton",
            )
            cursor.execute(f"CREATE ROLE {login} LOGIN NOINHERIT PASSWORD '{PASSWORD}'")
            qa.created.append(login)
            cursor.execute(f"GRANT USAGE ON SCHEMA hookstride_data TO {login}")
            for signature in (
                admission_signature,"versioned_bearer_inbound_snapshot(uuid,uuid)",
                "versioned_bearer_admission_heartbeat(uuid,text)",
                "versioned_billing_connection_identity()",
            ):
                cursor.execute(f"GRANT EXECUTE ON FUNCTION hookstride_data.{signature} TO {login}")
            cursor.execute(
                """INSERT INTO hookstride_data.versioned_billing_role_commission
                   VALUES('bearer_inbound',%s::regrole::oid,%s,%s,
                          clock_timestamp()+interval '1 hour')""",
                (login,qa.target,manifest),
            )
            cursor.execute(
                """INSERT INTO hookstride_data.versioned_bearer_proof_runtime
                   VALUES(true,%s::regrole::oid,%s,%s,'api-qa.example.com',%s,
                          clock_timestamp()-interval '1 second')""",
                (login,qa.target,manifest,profile),
            )
        cfg=connection.settings_dict
        dsn=make_conninfo(
            host=cfg["HOST"],port=cfg["PORT"],dbname=cfg["NAME"],user=login,password=PASSWORD,
            sslmode="verify-full",sslrootcert=os.environ["HOOKSTRIDE_BILLING_ROUTER_TEST_CA"],
        )
        owner_dsn=make_conninfo(
            host=cfg["HOST"],port=cfg["PORT"],dbname=cfg["NAME"],
            user=cfg["USER"],password=cfg["PASSWORD"],sslmode="disable",
        )
        with connect(dsn,autocommit=True) as role:
            role.execute(
                "SELECT hookstride_data.versioned_bearer_admission_heartbeat(%s,%s)",
                (qa.target,manifest),
            )
            with self.assertRaises(Error) as denied:
                role.execute("SELECT * FROM hookstride_data.versioned_bearer_proof_runtime")
            self.assertEqual(denied.exception.sqlstate,"42501")
        with connection.cursor() as cursor:
            cursor.execute(
                """SELECT count(*) FROM hookstride_data.versioned_billing_service_observation
                   WHERE kind='bearer_inbound' AND login_oid=%s::regrole::oid
                     AND target_id=%s AND runtime_manifest_digest=%s
                     AND observed_at<=clock_timestamp() AND expires_at>clock_timestamp()""",
                (login,qa.target,manifest),
            )
            self.assertEqual(cursor.fetchone(),(1,))
        owner=verified_user(
            email="bearer-atomic-admission@example.invalid",workspace_name="Bearer atomic fixture",
        )
        project=create_test_project(owner)
        workspace=project.account_id
        endpoint=Endpoint.objects.create(
            project=project,name="Synthetic bearer funded receiver",
            url="https://example.com/bearer-atomic",
        )
        with connection.cursor() as cursor:
            cursor.execute(
                """INSERT INTO hookstride_data.projects
                   (id,active,environment,monthly_limit,config_expires_at)
                   VALUES(%s,false,'production',0,TIMESTAMPTZ '1970-01-01 00:00:00+00')""",
                (project.pk,),
            )
        qa.observe_roles()
        qa.observe_private_wire()
        qa.observe_hold_notice()
        role_args={
            "worker_login":qa.roles["replay_worker"],"legacy_login":qa.legacy,
            "publisher_login":qa.roles["replay_publisher"],
            "delivery_key":b"d"*32,"inbound_key":b"i"*32,
        }
        with (
            qa.observed_mtls_edge(),
            override_settings(GO_INBOUND_ORIGIN="https://api-dev.hookstride.com"),
            connect(owner_dsn,autocommit=True) as target,
        ):
            self.assertEqual(bootstrap_pristine_versioned_free(
                target,workspace_id=workspace,expected_target_id=qa.target,
                runtime_manifest_digest=manifest,**role_args,
            ),"activated")
            free=EventPlanFreePeriod.objects.get(workspace_id=workspace)
            sources=[]
            for provider,secret,event_type in (
                ("telegram","synthetic-atomic-telegram-token_123","telegram.update"),
                ("chargebee","Basic "+base64.b64encode(b"synthetic:atomic-secret").decode(),
                 "subscription_created"),
            ):
                source=IncomingSource.objects.create(
                    project=project,provider=provider,go_managed=True,signing_secret=secret,
                    name=f"Synthetic {provider} funded admission",
                )
                EventRoute.objects.create(source=source,endpoint=endpoint,event_pattern=event_type)
                sources.append(source)
                with self.assertRaises(DatabaseError) as stale,transaction.atomic():
                    IncomingSource.objects.filter(pk=source.pk).update(
                        signing_secret="synthetic-invalid-ciphertext",
                    )
                self.assertEqual(stale.exception.__cause__.sqlstate,"HSB02")
            with transaction.atomic():
                self.assertEqual(_prepare_versioned_workspace_configuration_locked(
                    target,workspace_id=workspace,expected_target_id=qa.target,**role_args,
                ),"refreshed")
            with connect(qa.dsn("inbound_scope"),autocommit=True) as publisher:
                for source in sources:
                    self.assertEqual(publisher.execute(
                        "SELECT hookstride_data.publish_versioned_inbound_source(%s,%s,%s,%s)",
                        (qa.target,manifest,project.pk,source.pk),
                    ).fetchone(),(True,))
            for source in sources:
                with connect(dsn,autocommit=True) as bearer:
                    self.assertEqual(bearer.execute(
                        "SELECT count(*) FROM hookstride_data.versioned_bearer_inbound_snapshot"
                        "(%s,%s)",
                        (source.pk,uuid4()),
                    ).fetchone(),(0,))
                    with self.assertRaises(Error) as wrong_audience:
                        bearer.execute(
                            "SELECT * FROM hookstride_data.event_plan_inbound_snapshot(%s,%s)",
                            (source.pk,project.pk),
                        )
                    self.assertEqual(wrong_audience.exception.sqlstate,"42501")
                with (
                    connect(qa.dsn("inbound"),autocommit=True) as ordinary,
                    self.assertRaises(Error) as wrong_role,
                ):
                    ordinary.execute(
                        "SELECT * FROM hookstride_data.event_plan_inbound_snapshot(%s,%s)",
                        (source.pk,project.pk),
                    )
                self.assertEqual(wrong_role.exception.sqlstate,"HSB02")
                qa.go_test("TestVersionedBearerAtomicAdmissionHTTPS",{
                    "HOOKSTRIDE_BEARER_ADMISSION_DSN":dsn,
                    "HOOKSTRIDE_BEARER_ADMISSION_SOURCE":str(source.pk),
                    "HOOKSTRIDE_BEARER_ADMISSION_PROJECT":str(project.pk),
                    "HOOKSTRIDE_BEARER_ADMISSION_TARGET":str(qa.target),
                    "HOOKSTRIDE_BEARER_ADMISSION_MANIFEST":manifest,
                    "HOOKSTRIDE_BEARER_ADMISSION_PROVIDER":source.provider,
                    "HOOKSTRIDE_BEARER_ADMISSION_PROFILE":profile,
                })
            with connection.cursor() as cursor:
                cursor.execute(
                    """SELECT count(*),sum(units),
                              sum(CASE WHEN payload_bytes>65536 THEN units ELSE 0 END),
                              bool_and(policy='payload-64kib-v1')
                       FROM hookstride_data.event_plan_meter_receipts
                       WHERE project_id=%s AND kind='inbound'""",
                    (project.pk,),
                )
                self.assertEqual(cursor.fetchone(),(3,5,4,True))
                cursor.execute(
                    "SELECT consumed FROM hookstride_data.event_plan_meter_lots "
                    "WHERE free_period_id=%s",
                    (free.pk,),
                )
                self.assertEqual(cursor.fetchone(),(5,))
                for table,column in (
                    ("inbound_receipts","project_id"),("events","project_id"),
                    ("delivery_outbox","scope_project"),
                    ("versioned_bearer_receipt_origins","project_id"),
                    ("versioned_bearer_edge_nonces","project_id"),
                ):
                    cursor.execute(
                        f"SELECT count(*) FROM hookstride_data.{table} WHERE {column}=%s",
                        (project.pk,),
                    )
                    expected={
                        "inbound_receipts":3,"events":2,"delivery_outbox":2,
                        "versioned_bearer_receipt_origins":3,"versioned_bearer_edge_nonces":5,
                    }[table]
                    self.assertEqual(cursor.fetchone(),(expected,))
                cursor.execute(
                    """SELECT bool_and(r.versioned_acceptance_xid=o.acceptance_xid
                                   AND o.acceptance_xid=m.versioned_acceptance_xid
                                   AND r.versioned_bearer_provider=o.provider)
                       FROM hookstride_data.inbound_receipts r
                       JOIN hookstride_data.versioned_bearer_receipt_origins o ON o.receipt_id=r.id
                       JOIN hookstride_data.event_plan_meter_receipts m ON m.receipt_id=r.id
                         AND m.project_id=r.project_id
                       WHERE r.project_id=%s""",(project.pk,),
                )
                self.assertEqual(cursor.fetchone(),(True,))
            self._exercise_bearer_held_replenishment(
                qa,manifest,owner,project,sources[0],endpoint,free,target,role_args,dsn,profile,
            )


    def _exercise_bearer_held_replenishment(
        self,qa,manifest,owner,project,source,endpoint,free,target,role_args,dsn,profile,
    ):
        import hashlib
        from datetime import timedelta
        from decimal import Decimal
        from unittest.mock import patch
        from uuid import uuid4

        from django.utils import timezone
        from psycopg import Error, connect

        from apps.billing.event_plan_runtime import activate_paid_event_plan
        from apps.billing.models import EventPlanCheckoutQuote, EventPlanPurchase
        from apps.billing.usd_pricing import RateObservation
        from apps.billing.views import _reconcile_verified_payment
        from apps.controlplane.go_versioned_project_commission import (
            _prepare_versioned_workspace_configuration_locked,
        )
        from apps.controlplane.models import BillingRecord
        from apps.ingress.models import IncomingSource
        from tests.test_billing_payment_intents import client_for, initialize

        workspace=project.account_id
        # Actual owner-only synthetic debits, not a counter rewrite or
        # customer traffic. The existing Free lot already consumed five.
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT lot_id FROM hookstride_data.event_plan_meter_lots WHERE free_period_id=%s",
                (free.pk,),
            )
            lot=cursor.fetchone()[0]
        for first in range(0,12499,500):
            with transaction.atomic(),connection.cursor() as cursor:
                cursor.execute(
                    """UPDATE hookstride_data.event_plan_meter_lots
                       SET authority_until=least(clock_timestamp()+interval '100 seconds',
                                                 period_ends_at)
                       WHERE lot_id=%s""",(lot,),
                )
                for index in range(first,min(first+500,12499)):
                    receipt=uuid4()
                    size=65537 if index==12498 else 262144
                    cursor.execute(
                        "SELECT * FROM hookstride_data.event_plan_meter_debit"
                        "(%s,%s,%s,%s,%s,%s,%s)",
                        (workspace,qa.target,project.pk,receipt,"outbound",size,
                         hashlib.sha256(receipt.bytes).hexdigest()),
                    )
                    self.assertEqual(
                        cursor.fetchone(),("payload-64kib-v1",2 if index==12498 else 4,False),
                    )
        qa.observe_roles()
        qa.observe_private_wire()
        qa.observe_hold_notice()
        with connect(dsn,autocommit=True) as bearer:
            bearer.execute(
                "SELECT hookstride_data.versioned_bearer_admission_heartbeat(%s,%s)",
                (qa.target,manifest),
            )
        with qa.observed_mtls_edge():
            with transaction.atomic():
                _prepare_versioned_workspace_configuration_locked(
                    target,workspace_id=workspace,expected_target_id=qa.target,**role_args,
                )
            with connect(qa.dsn("inbound_scope"),autocommit=True) as publisher:
                self.assertEqual(publisher.execute(
                    "SELECT hookstride_data.publish_versioned_inbound_source(%s,%s,%s,%s)",
                    (qa.target,manifest,project.pk,source.pk),
                ).fetchone(),(True,))
            qa.go_test("TestVersionedBearerAtomicAdmissionHTTPS",{
                "HOOKSTRIDE_BEARER_ADMISSION_MODE":"hold",
                "HOOKSTRIDE_BEARER_ADMISSION_DSN":dsn,
                "HOOKSTRIDE_BEARER_ADMISSION_SOURCE":str(source.pk),
                "HOOKSTRIDE_BEARER_ADMISSION_PROJECT":str(project.pk),
                "HOOKSTRIDE_BEARER_ADMISSION_TARGET":str(qa.target),
                "HOOKSTRIDE_BEARER_ADMISSION_MANIFEST":manifest,
                "HOOKSTRIDE_BEARER_ADMISSION_PROVIDER":"telegram",
                "HOOKSTRIDE_BEARER_ADMISSION_PROFILE":profile,
            })
            with connection.cursor() as cursor:
                cursor.execute(
                    """SELECT h.id,r.id,i.event_id,o.first_nonce,o.acceptance_xid
                       FROM hookstride_data.event_plan_holds h
                       JOIN hookstride_data.inbound_receipts r ON r.id=h.inbound_receipt_id
                       JOIN hookstride_data.event_plan_hold_items i ON i.hold_id=h.id
                       JOIN hookstride_data.versioned_bearer_receipt_origins o ON o.receipt_id=r.id
                       WHERE h.project_id=%s AND r.external_id='64232' AND h.state='held'
                         AND r.credit_hold_status='held_for_credits'""",(project.pk,),
                )
                hold,receipt,event,nonce,origin_xid=cursor.fetchone()
                cursor.execute(
                    "SELECT consumed FROM hookstride_data.event_plan_meter_lots WHERE lot_id=%s",
                    (lot,),
                )
                self.assertEqual(cursor.fetchone(),(49999,))
                cursor.execute(
                    "SELECT count(*) FROM hookstride_data.delivery_outbox WHERE event_id=%s",
                    (event,),
                )
                self.assertEqual(cursor.fetchone(),(0,))
                cursor.execute(
                    "SELECT count(*) FROM hookstride_data.event_plan_meter_receipts "
                    "WHERE receipt_id=%s",
                    (receipt,),
                )
                self.assertEqual(cursor.fetchone(),(0,))
            with transaction.atomic(),connection.cursor() as cursor:
                IncomingSource.objects.filter(pk=source.pk).update(provider="chargebee")
                cursor.execute(
                    """SELECT hookstride_data.versioned_bearer_held_origin_matches(
                         %s,src.provider,p.activation_id,p.snapshot_sha256)
                       FROM public.ingress_incomingsource src
                       JOIN hookstride_data.event_plan_inbound_source_projection p
                         ON p.source_id=src.id
                       WHERE src.id=%s""",(hold,source.pk),
                )
                self.assertEqual(cursor.fetchone(),(False,))
                transaction.set_rollback(True)
            # Explicit synthetic historical expired receipt, analogous to
            # the existing signed hold expiry fixture. No clock override.
            expired_receipt,expired_hold,expired_event=uuid4(),uuid4(),uuid4()
            body='{"update_id":64233,"message":{"synthetic":true}}'
            fingerprint=hashlib.sha256(body.encode()).digest()
            accepted=timezone.now()-timedelta(hours=25)
            expires=accepted+timedelta(hours=24)
            with transaction.atomic(),connection.cursor() as cursor:
                cursor.execute(
                    """SELECT activation_id,snapshot_sha256
                       FROM hookstride_data.event_plan_inbound_source_projection
                       WHERE source_id=%s""",
                    (source.pk,),
                )
                activation,snapshot=cursor.fetchone()
                cursor.execute(
                    """INSERT INTO hookstride_data.inbound_receipts(
                       project_id,source_id,external_id,id,fingerprint,routed,accepted_at)
                       VALUES(%s,%s,'64233',%s,%s,1,%s)""",
                    (project.pk,source.pk,expired_receipt,fingerprint,accepted),
                )
                cursor.execute(
                    """INSERT INTO hookstride_data.event_plan_holds(
                       id,workspace_id,project_id,target_id,runtime_manifest_digest,hold_kind,
                       inbound_receipt_id,inbound_source_id,inbound_raw_bytes,inbound_routed,
                       inbound_event_type,receipt_scope,receipt_key,fingerprint,items,stored_bytes,
                       accepted_at,expires_at)
                       VALUES(%s,%s,%s,%s,%s,'inbound',%s,%s,%s,1,'telegram.update',
                              %s,'64233',%s,1,4096,%s,%s)""",
                    (expired_hold,workspace,project.pk,qa.target,manifest,expired_receipt,
                     source.pk,len(body.encode()),f"inbound:{source.pk}",
                     fingerprint,accepted,expires),
                )
                cursor.execute(
                    "INSERT INTO hookstride_data.event_plan_hold_schedule VALUES(%s,%s)",
                    (expired_hold,accepted),
                )
                cursor.execute(
                    """INSERT INTO hookstride_data.events(
                       id,project_id,destination_id,event_type,payload,status,created_at,
                       idempotency_key,source_id,credit_hold_expires_at,versioned_hold_id)
                       VALUES(%s,%s,%s,'telegram.update',%s::jsonb,'held_for_credits',
                              %s,%s,%s,%s,%s)""",
                    (expired_event,project.pk,endpoint.pk,body,accepted,
                     f"inbound:{expired_receipt}",source.pk,expires,expired_hold),
                )
                cursor.execute(
                    """INSERT INTO hookstride_data.event_plan_hold_items(
                       hold_id,event_id,destination_id,queue_kind,raw_bytes,body_digest)
                       VALUES(%s,%s,%s,'http',%s,sha256(convert_to((%s::jsonb)::text,'UTF8')))""",
                    (expired_hold,expired_event,endpoint.pk,len(body.encode()),body),
                )
                cursor.execute(
                    """UPDATE hookstride_data.inbound_receipts SET versioned_hold_id=%s,
                       credit_hold_status='held_for_credits',credit_hold_expires_at=%s
                       WHERE id=%s AND source_id=%s""",
                    (expired_hold,expires,expired_receipt,source.pk),
                )
                cursor.execute(
                    "UPDATE hookstride_data.credit_hold_runtime SET active_items=active_items+1, "
                    "active_bytes=active_bytes+4096 WHERE singleton",
                )
                cursor.execute(
                    """SELECT hookstride_data.bind_versioned_bearer_receipt(
                       %s,%s,%s,%s,'telegram',%s,'64233','telegram.update',%s,false,%s,%s,%s,
                       'api-qa.example.com',%s)""",
                    (source.pk,project.pk,activation,snapshot,body,expired_receipt,uuid4(),
                     hashlib.sha256(uuid4().bytes).digest(),
                     timezone.now().replace(microsecond=0),profile),
                )
                self.assertEqual(cursor.fetchone(),(True,))
            # The prior full fixture already approved the exact Team policy
            # and sandbox evidence. Repeat the real quote, consent and actual
            # reconciliation flow with no external provider call.
            client=client_for(owner)
            prefix=f"/control/v2/projects/{project.pk}/billing/"
            preview=client.post(
                prefix+"pricing-preview/",{"plan":"team","event_units":250000},
                format="json",secure=True,
            )
            self.assertEqual(preview.status_code,200,preview.data)
            with (
                patch("apps.billing.event_plan_api.observed_rate",
                      return_value=RateObservation(Decimal("10"),timezone.now())),
                patch("apps.billing.event_plan_api._paystack",side_effect=initialize),
            ):
                quote=client.post(
                    prefix+"event-plans/quote/",{"preview_quote":preview.data["quote"]},
                    format="json",secure=True,
                )
                self.assertEqual(quote.status_code,201,quote.data)
                initial=client.post(prefix+"event-plans/payment-intent/",{
                    "quote_id":quote.data["quote_id"],"terms_digest":quote.data["terms_digest"],
                    "terms_version":quote.data["terms_version"],
                    "expected_amount_minor":quote.data["amount_minor"],
                    "currency":"GHS","accepted":True,
                },format="json",secure=True,HTTP_IDEMPOTENCY_KEY=str(uuid4()))
                self.assertEqual(initial.status_code,201,initial.data)
            charge=BillingRecord.objects.get(external_id=initial.data["reference"])
            paid_quote=EventPlanCheckoutQuote.objects.get(intent__charge=charge)
            payment={
                "reference":charge.external_id,"amount":charge.amount_minor,
                "currency":charge.currency,"status":"success","domain":"test",
                "paid_at":paid_quote.intent.created_at.isoformat(),
            }
            with patch("apps.billing.views._paystack",return_value=payment):
                self.assertEqual(_reconcile_verified_payment(charge.external_id),"succeeded")
            purchase=EventPlanPurchase.objects.get(record=charge)
            def prepare(wid,tid,expected_manifest):
                self.assertEqual((wid,tid,expected_manifest),(workspace,qa.target,manifest))
                _prepare_versioned_workspace_configuration_locked(
                    target,workspace_id=wid,expected_target_id=tid,**role_args,
                )
            purchase=activate_paid_event_plan(
                workspace_id=workspace,purchase_id=purchase.pk,target_id=qa.target,
                prepare_delivery=prepare,
            )
            self.assertIsNotNone(purchase.activated_at)
            # No edge heartbeat can stand in for historical receipt evidence.
            # Expire only the disposable role lease, not the source or worker.
            with connection.cursor() as cursor:
                cursor.execute(
                    """UPDATE hookstride_data.versioned_bearer_proof_runtime
                       SET authority_until=clock_timestamp()-interval '1 second' WHERE singleton""",
                )
                cursor.execute(
                    "SELECT hookstride_data.versioned_bearer_admission_role_commissioned(true)",
                )
                self.assertEqual(cursor.fetchone(),(False,))
            with connect(qa.dsn("inbound_scope"),autocommit=True) as publisher:
                self.assertEqual(publisher.execute(
                    "SELECT hookstride_data.publish_versioned_inbound_source(%s,%s,%s,%s)",
                    (qa.target,manifest,project.pk,source.pk),
                ).fetchone(),(True,))
            with connect(qa.dsn("hold_worker"),autocommit=True) as worker:
                worker.execute(
                    "SELECT hookstride_data.event_plan_hold_heartbeat(%s,%s)",(qa.target,manifest),
                )
                with self.assertRaises(Error) as foreign:
                    worker.execute(
                        "SELECT hookstride_data.process_event_plan_hold(%s,%s,true)",
                        (uuid4(),expired_hold),
                    )
                self.assertEqual(foreign.exception.sqlstate,"HS404")
                self.assertEqual(worker.execute(
                    "SELECT hookstride_data.process_event_plan_hold(%s,%s,true)",
                    (project.pk,expired_hold),
                ).fetchone(),("expired",))
                self.assertEqual(worker.execute(
                    "SELECT hookstride_data.process_event_plan_hold(%s,%s,true)",(project.pk,hold),
                ).fetchone(),("released",))
            with connection.cursor() as cursor:
                cursor.execute(
                    """SELECT r.credit_hold_status,e.status,m.units,o.first_nonce,o.acceptance_xid,
                              EXISTS(SELECT FROM hookstride_data.delivery_outbox q
                                     WHERE q.event_id=e.id)
                       FROM hookstride_data.inbound_receipts r
                       JOIN hookstride_data.events e ON e.versioned_hold_id=r.versioned_hold_id
                       JOIN hookstride_data.event_plan_meter_receipts m ON m.receipt_id=r.id
                         AND m.project_id=r.project_id
                       JOIN hookstride_data.versioned_bearer_receipt_origins o ON o.receipt_id=r.id
                       WHERE r.id=%s AND e.id=%s""",(receipt,event),
                )
                self.assertEqual(cursor.fetchone(),("released","pending",2,nonce,origin_xid,True))
                cursor.execute(
                    "SELECT count(*) FROM hookstride_data.versioned_bearer_edge_nonces "
                    "WHERE receipt_id=%s",
                    (receipt,),
                )
                self.assertEqual(cursor.fetchone(),(2,))
                cursor.execute(
                    """SELECT r.credit_hold_status,e.status,e.payload='null'::jsonb,
                              NOT EXISTS(SELECT FROM hookstride_data.event_plan_meter_receipts m
                                         WHERE m.receipt_id=r.id),
                              NOT EXISTS(SELECT FROM hookstride_data.delivery_outbox q
                                         WHERE q.event_id=e.id)
                       FROM hookstride_data.inbound_receipts r
                       JOIN hookstride_data.events e ON e.versioned_hold_id=r.versioned_hold_id
                       WHERE r.id=%s AND e.id=%s""",(expired_receipt,expired_event),
                )
                self.assertEqual(
                    cursor.fetchone(),("expired_for_credits","expired_for_credits",True,True,True),
                )


    def _exercise_bearer_projection_preparation(self, qa):
        import base64
        import hashlib
        from uuid import uuid4

        from django.db import DatabaseError
        from django.test import override_settings
        from psycopg import connect

        from apps.controlplane.go_versioned_project_commission import (
            _prepare_versioned_workspace_configuration_locked,
        )
        from apps.controlplane.passwordless import verified_user
        from apps.ingress.models import EventRoute, IncomingSource
        from apps.ingress.versioned_bearer_profile import attest_bearer_source_profile
        from apps.webhooks.models import Endpoint
        from tests.project_fixtures import create_test_project

        # Actual owner configuration publication, deliberately before any
        # Free/paid grant or permanent billing lineage. This tests the
        # encrypted source→target projection, not admission or activation.
        owner = verified_user(
            email="bearer-projection-fixture@example.invalid",
            workspace_name="Bearer projection fixture",
        )
        project = create_test_project(owner)
        endpoint = Endpoint.objects.create(
            project=project, name="Synthetic projection receiver",
            url="https://example.com/projection",
        )
        providers = (
            ("telegram", "synthetic-projection-token_123", "telegram.update"),
            ("chargebee", "Basic " + base64.b64encode(b"synthetic:projection-secret").decode(),
             "subscription_created"),
        )
        sources = []
        for provider, secret, event_type in providers:
            source = IncomingSource.objects.create(
                project=project, provider=provider, go_managed=True,
                signing_secret=secret, name=f"Synthetic {provider} projection",
            )
            EventRoute.objects.create(
                source=source, endpoint=endpoint, event_pattern=event_type,
            )
            sources.append(source)
        with connection.cursor() as cursor:
            cursor.execute(
                """INSERT INTO hookstride_data.projects
                   (id,active,environment,monthly_limit,config_expires_at)
                   VALUES(%s,false,'production',0,TIMESTAMPTZ '1970-01-01 00:00:00+00')""",
                (project.pk,),
            )
        cfg = connection.settings_dict
        owner_dsn = make_conninfo(
            host=cfg["HOST"],port=cfg["PORT"],dbname=cfg["NAME"],
            user=cfg["USER"],password=cfg["PASSWORD"],sslmode="disable",
        )
        with (
            self.assertRaises(DatabaseError) as unactivated,
            override_settings(GO_INBOUND_ORIGIN="https://api-dev.hookstride.com"),
            connect(owner_dsn,autocommit=True) as target,
            transaction.atomic(),
        ):
            self.assertEqual(
                _prepare_versioned_workspace_configuration_locked(
                    target, workspace_id=project.account_id, expected_target_id=qa.target,
                    worker_login=qa.roles["replay_worker"], legacy_login=qa.legacy,
                    publisher_login=qa.roles["replay_publisher"], delivery_key=b"d"*32,
                    inbound_key=b"i"*32, pristine_free=True,
                ),
                "draining",
            )
            for source in sources:
                with connection.cursor() as cursor:
                    cursor.execute(
                        """SELECT proof.activation_id,proof.snapshot_sha256,proof.config_generation,
                                  proof.source_ciphertext_sha256,proof.source_revision,
                                  proof.publication_xid=receipt.transaction_id,
                                  proof.snapshot_sha256=sha256(c.config)
                           FROM hookstride_data.versioned_bearer_projection_proofs proof
                           JOIN hookstride_data.versioned_delivery_configuration_receipt receipt
                             ON receipt.project_id=proof.project_id
                           JOIN hookstride_data.inbound_source_configs c
                             ON c.project_id=proof.project_id AND c.id=proof.source_id
                           WHERE proof.source_id=%s""", (source.pk,),
                    )
                    (activation,snapshot,generation,ciphertext,revision,
                     same_xid,same_snapshot)=cursor.fetchone()
                    self.assertGreater(generation,0)
                    self.assertEqual(
                        ciphertext,hashlib.sha256(source.signing_secret.encode()).digest(),
                    )
                    self.assertEqual(revision,source.updated_at)
                    self.assertTrue(same_xid and same_snapshot)
                    args=(source.pk,project.pk,project.account_id,qa.target,activation,snapshot)
                    check=(
                        "SELECT hookstride_data.versioned_bearer_projection_matches"
                        "(%s,%s,%s,%s,%s,%s,%s)"
                    )
                    cursor.execute(check,(*args,False))
                    self.assertEqual(cursor.fetchone(),(True,))
                    cursor.execute(check,(*args,True))
                    self.assertEqual(cursor.fetchone(),(False,))
                    foreign=(source.pk,project.pk,uuid4(),qa.target,activation,snapshot)
                    cursor.execute(check,(*foreign,False))
                    self.assertEqual(cursor.fetchone(),(False,))
                # A current profile alone cannot make a stale target secret
                # authoritative, even when the source revision is unchanged.
                with transaction.atomic():
                    rotated = IncomingSource.objects.get(pk=source.pk)
                    rotated.signing_secret = (
                        "synthetic-rotated-projection-token_123"
                        if source.provider=="telegram" else
                        "Basic "+base64.b64encode(b"synthetic:rotated-projection").decode()
                    )
                    rotated.save(update_fields=["signing_secret"])
                    self.assertEqual(rotated.updated_at,source.updated_at)
                    self.assertTrue(attest_bearer_source_profile(source.pk))
                    with connection.cursor() as cursor:
                        cursor.execute(check,(*args,False))
                        self.assertEqual(cursor.fetchone(),(False,))
                    transaction.set_rollback(True)
                with (
                    self.assertRaises(DatabaseError) as forged, transaction.atomic(),
                    connection.cursor() as cursor,
                ):
                    cursor.execute(
                        "UPDATE hookstride_data.versioned_bearer_projection_proofs "
                        "SET snapshot_sha256=sha256(convert_to('forged','UTF8')) "
                        "WHERE source_id=%s",
                        (source.pk,),
                    )
                self.assertEqual(forged.exception.__cause__.sqlstate,"HSB02")
                with (
                    self.assertRaises(DatabaseError) as unavailable, transaction.atomic(),
                    connection.cursor() as cursor,
                ):
                    cursor.execute(
                        "SELECT hookstride_data.versioned_bearer_source_scope(%s,%s,%s,%s,%s,%s)",
                        (source.pk,project.pk,activation,snapshot,qa.target,source.provider),
                    )
                self.assertEqual(unavailable.exception.__cause__.sqlstate,"HSB02")
        # A complete configuration projection is only provisional until
        # the existing independent billing lineage commits. Never weaken it.
        self.assertEqual(unactivated.exception.__cause__.sqlstate,"HSB02")
        self.assertIn(
            "versioned delivery configuration receipt unavailable",str(unactivated.exception),
        )
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT versioned_billing_target_id,versioned_delivery_target_id "
                "FROM hookstride_data.projects WHERE id=%s",(project.pk,),
            )
            self.assertEqual(cursor.fetchone(),(None,None))
            cursor.execute(
                "SELECT count(*) FROM hookstride_data.versioned_bearer_projection_proofs "
                "WHERE project_id=%s", (project.pk,),
            )
            self.assertEqual(cursor.fetchone(),(0,))
            cursor.execute(
                "SELECT count(*) FROM hookstride_data.event_plan_meter_lots WHERE workspace_id=%s",
                (project.account_id,),
            )
            self.assertEqual(cursor.fetchone(),(0,))
            cursor.execute(
                "SELECT count(*) FROM hookstride_data.inbound_receipts WHERE project_id=%s",
                (project.pk,),
            )
            self.assertEqual(cursor.fetchone(),(0,))

    def _exercise_bearer_receipt_proof(self, qa):
        import base64
        import hashlib
        from datetime import timedelta
        from uuid import uuid4

        from django.db import DatabaseError
        from django.test import override_settings
        from django.utils import timezone
        from psycopg import Error, connect

        from apps.controlplane.go_inbound_sync import seal_managed_source_projection
        from apps.controlplane.passwordless import verified_user
        from apps.ingress.models import EventRoute, IncomingSource
        from apps.ingress.versioned_bearer_profile import attest_bearer_source_profile
        from apps.webhooks.models import Endpoint, Project
        from tests.project_fixtures import create_test_project
        from tests.versioned_billing_qa_fixture import PASSWORD

        # A never-versioned synthetic workspace permits its existing legacy
        # provider rows. This proves receipt binding only: no new paid provider
        # shape, source setup, event acceptance, hold or financial grant.
        owner = verified_user(
            email="bearer-proof-fixture@example.invalid", workspace_name="Bearer proof fixture",
        )
        project = create_test_project(owner)
        Project.objects.filter(pk=project.pk,django_admission_epoch__isnull=True).update(
            django_admission_epoch=uuid4(),
        )
        project.refresh_from_db()
        endpoint = Endpoint.objects.create(
            project=project, name="Synthetic proof receiver", url="https://example.com/fixture",
        )
        cases = (
            ("telegram", "synthetic-telegram-token_123", '{"update_id":6423,"message":{"x":1}}',
             "6423", "telegram.update"),
            ("chargebee", "Basic "+base64.b64encode(b"synthetic:chargebee-secret").decode(),
             '{"id":"ev_fixture","event_type":"subscription_created","content":{"x":1}}',
             "ev_fixture", "subscription_created"),
        )
        sources = {}
        for provider, secret, _, _, event_type in cases:
            source = IncomingSource.objects.create(
                project=project, provider=provider, name=f"Synthetic {provider} proof",
                go_managed=True, signing_secret=secret, routing="rules",
            )
            EventRoute.objects.create(source=source, endpoint=endpoint, event_pattern=event_type)
            sources[provider] = source
        with override_settings(GO_INBOUND_ORIGIN="https://api-dev.hookstride.com"):
            sealed, revisions = seal_managed_source_projection(
                project.pk, b"b"*32, fleet=True, trusted_reference_ids=set(),
            )
        snapshots = dict(sealed)
        self.assertEqual(set(snapshots), {source.pk for source in sources.values()})
        activation = uuid4()
        login = "billing_full_qa_bearer_proof"
        profile = "d"*64
        signature = (
            "uuid,uuid,uuid,bytea,text,text,text,text,uuid,boolean,uuid,bytea,"
            "timestamptz,text,text"
        )
        wrapper = "hookstride_data.versioned_bearer_bind_receipt"
        internal = "hookstride_data.bind_versioned_bearer_receipt"
        placeholders = ",".join(["%s"]*15)
        with connection.cursor() as cursor:
            cursor.execute(
                """INSERT INTO hookstride_data.projects(id,active,environment,monthly_limit,
                       config_expires_at) VALUES(%s,true,'production',0,
                       clock_timestamp()+interval '110 seconds')""", (project.pk,),
            )
            cursor.execute(
                "INSERT INTO hookstride_data.workspace_intake_projects VALUES(%s,%s)",
                (project.pk,project.account_id),
            )
            cursor.execute(
                """INSERT INTO hookstride_data.managed_inbound_authority
                   (project_id,activation_id,expires_at)
                   VALUES(%s,%s,clock_timestamp()+interval '110 seconds')""",
                (project.pk,activation),
            )
            for source in sources.values():
                cursor.execute(
                    """INSERT INTO hookstride_data.inbound_source_configs
                       (id,project_id,config,expires_at,control_revision)
                       VALUES(%s,%s,%s,clock_timestamp()+interval '110 seconds',%s)""",
                    (source.pk,project.pk,snapshots[source.pk],revisions[source.pk]),
                )
            cursor.execute(f"CREATE ROLE {login} LOGIN NOINHERIT PASSWORD '{PASSWORD}'")
            qa.created.append(login)
            cursor.execute(f"GRANT USAGE ON SCHEMA hookstride_data TO {login}")
            cursor.execute(f"GRANT EXECUTE ON FUNCTION {wrapper}({signature}) TO {login}")
            cursor.execute(
                """INSERT INTO hookstride_data.versioned_bearer_proof_runtime
                   VALUES(true,%s::regrole::oid,%s,%s,'api-qa.example.com',%s,
                          clock_timestamp()+interval '110 seconds')""",
                (login,qa.target,qa.manifest,profile),
            )
            cursor.execute("SELECT hookstride_data.versioned_bearer_proof_tables_private()")
            self.assertEqual(cursor.fetchone(),(True,))
        # The source owner must independently validate actual decrypted
        # credentials before any bearer receipt proof may bind. The exact
        # persisted ciphertext/revision, not a raw credential, is recorded.
        for provider, _, _, _, _ in cases:
            source = sources[provider]
            self.assertTrue(attest_bearer_source_profile(source.pk))
            with connection.cursor() as cursor:
                cursor.execute(
                    """SELECT provider,credential_profile,source_revision,
                              ciphertext_sha256
                       FROM hookstride_data.versioned_bearer_source_profiles
                       WHERE source_id=%s""", (source.pk,),
                )
                self.assertEqual(cursor.fetchone(),(
                    provider,
                    "telegram-secret-token-v1" if provider=="telegram" else "chargebee-basic-v1",
                    source.updated_at, hashlib.sha256(source.signing_secret.encode()).digest(),
                ))
                cursor.execute(
                    "SELECT hookstride_data.versioned_bearer_source_profile_current"
                        "(%s,%s,%s,%s)",
                    (source.pk,project.pk,project.account_id,qa.target),
                )
                self.assertEqual(cursor.fetchone(),(True,))
            with transaction.atomic():
                # Exact credential/revision changes invalidate the previous
                # proof, even if provider and workspace have not changed.
                IncomingSource.objects.filter(pk=source.pk).update(
                    signing_secret="synthetic-invalid-ciphertext",
                )
                with connection.cursor() as cursor:
                    cursor.execute(
                        "SELECT hookstride_data.versioned_bearer_source_profile_current"
                        "(%s,%s,%s,%s)",
                        (source.pk,project.pk,project.account_id,qa.target),
                    )
                    self.assertEqual(cursor.fetchone(),(False,))
                self.assertFalse(attest_bearer_source_profile(source.pk))
                transaction.set_rollback(True)
            with transaction.atomic():
                rotated = IncomingSource.objects.get(pk=source.pk)
                rotated.signing_secret = (
                    "synthetic-rotated-telegram-token_123"
                    if provider=="telegram" else
                    "Basic "+base64.b64encode(b"synthetic:rotated-secret").decode()
                )
                rotated.save(update_fields=["signing_secret","updated_at"])
                with connection.cursor() as cursor:
                    cursor.execute(
                        "SELECT hookstride_data.versioned_bearer_source_profile_current"
                        "(%s,%s,%s,%s)",
                        (source.pk,project.pk,project.account_id,qa.target),
                    )
                    # Normal source save now atomically attests the new
                    # credential; the separate stale-projection test still
                    # requires rejection until target config is republished.
                    self.assertEqual(cursor.fetchone(),(True,))
                with connection.cursor() as cursor:
                    cursor.execute(
                        "SELECT source_revision,ciphertext_sha256 "
                        "FROM hookstride_data.versioned_bearer_source_profiles WHERE source_id=%s",
                        (rotated.pk,),
                    )
                    self.assertEqual(cursor.fetchone(),(
                        rotated.updated_at,hashlib.sha256(rotated.signing_secret.encode()).digest(),
                    ))
                transaction.set_rollback(True)
        invalid = IncomingSource.objects.create(
            project=project,provider="chargebee",name="Incompatible profile fixture",
            go_managed=True,signing_secret="old-arbitrary-header-token",
            routing="rules",is_active=False,
        )
        self.assertFalse(attest_bearer_source_profile(invalid.pk))
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT count(*) FROM hookstride_data.versioned_bearer_source_profiles "
                "WHERE source_id=%s",
                (invalid.pk,),
            )
            self.assertEqual(cursor.fetchone(),(0,))
            cursor.execute(
                "SELECT hookstride_data.attest_versioned_bearer_source_profile"
                    "(%s,%s,%s,%s,%s,%s,%s)",
                (sources["telegram"].pk,project.pk,uuid4(),"telegram","telegram-secret-token-v1",
                 sources["telegram"].updated_at,
                 hashlib.sha256(sources["telegram"].signing_secret.encode()).digest()),
            )
            self.assertEqual(cursor.fetchone(),(False,))
        erased = IncomingSource.objects.create(
            project=project,provider="telegram",name="Synthetic profile erasure fixture",
            go_managed=True,signing_secret="synthetic-erasure-token_123",
            routing="rules",is_active=False,
        )
        erased_id = erased.pk
        self.assertTrue(attest_bearer_source_profile(erased_id))
        erased.delete()
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT count(*) FROM hookstride_data.versioned_bearer_source_profiles "
                "WHERE source_id=%s", (erased_id,),
            )
            self.assertEqual(cursor.fetchone(),(0,))
        invalid.delete()
        cfg = connection.settings_dict
        dsn = make_conninfo(
            host=cfg["HOST"],port=cfg["PORT"],dbname=cfg["NAME"],user=login,password=PASSWORD,
            sslmode="verify-full",sslrootcert=os.environ["HOOKSTRIDE_BILLING_ROUTER_TEST_CA"],
        )

        with connect(dsn,autocommit=True) as restricted, self.assertRaises(Error) as denied:
            restricted.execute(
                "SELECT hookstride_data.attest_versioned_bearer_source_profile"
                "(%s,%s,%s,%s,%s,%s,%s)",
                (sources["telegram"].pk,project.pk,project.account_id,
                 "telegram","telegram-secret-token-v1",
                 sources["telegram"].updated_at,
                 hashlib.sha256(sources["telegram"].signing_secret.encode()).digest()),
            )
        self.assertEqual(denied.exception.sqlstate,"42501")

        def arguments(source, provider, body, key, event_type, receipt, duplicate=True):
            return [
                source.pk,project.pk,activation,hashlib.sha256(snapshots[source.pk]).digest(),
                provider,body,key,event_type,receipt,duplicate,uuid4(),
                hashlib.sha256(uuid4().bytes).digest(),timezone.now().replace(microsecond=0),
                "api-qa.example.com",profile,
            ]

        def refused(role, values, expected):
            with self.assertRaises(Error) as error:
                role.execute(f"SELECT {wrapper}({placeholders})", values)
            self.assertEqual(error.exception.sqlstate, expected)

        for provider, _, body, key, event_type in cases:
            source = sources[provider]
            receipt = uuid4()
            fingerprint = hashlib.sha256(body.encode()).digest()
            values = arguments(source,provider,body,key,event_type,receipt,duplicate=False)
            # Synthetic owner creates the canonical receipt and its origin in
            # the same physical transaction. A future intake wrapper will do
            # this after actual admission; no accepted event/debit here.
            with transaction.atomic(),connection.cursor() as cursor:
                cursor.execute(
                    """INSERT INTO hookstride_data.inbound_receipts
                       (project_id,source_id,external_id,id,fingerprint,routed)
                       VALUES(%s,%s,%s,%s,%s,0)""",
                    (project.pk,source.pk,key,receipt,fingerprint),
                )
                cursor.execute(f"SELECT {internal}({placeholders})",values)
                self.assertEqual(cursor.fetchone(),(True,))
            # Genuine synthetic HTTPS edge HMAC, HTTP origin and separate
            # restricted verify-full PostgreSQL session. Same proof replay is
            # rejected; fresh nonce can bind only the identical old receipt.
            qa.go_test("TestVersionedBearerReceiptRestrictedHTTPS",{
                "HOOKSTRIDE_BEARER_PROOF_DSN":dsn,
                "HOOKSTRIDE_BEARER_PROOF_PROVIDER":provider,
                "HOOKSTRIDE_BEARER_PROOF_SOURCE":str(source.pk),
                "HOOKSTRIDE_BEARER_PROOF_PROJECT":str(project.pk),
                "HOOKSTRIDE_BEARER_PROOF_ACTIVATION":str(activation),
                "HOOKSTRIDE_BEARER_PROOF_RECEIPT":str(receipt),
                "HOOKSTRIDE_BEARER_PROOF_PROFILE":profile,
                "HOOKSTRIDE_BEARER_PROOF_NONCE_ONE":str(uuid4()),
                "HOOKSTRIDE_BEARER_PROOF_NONCE_TWO":str(uuid4()),
                "HOOKSTRIDE_BEARER_PROOF_BODY":base64.b64encode(body.encode()).decode(),
                "HOOKSTRIDE_BEARER_PROOF_SNAPSHOT":values[3].hex(),
            })
            with connect(dsn,autocommit=True) as role:
                for sql in (
                    "SELECT * FROM hookstride_data.versioned_bearer_edge_nonces",
                    f"SELECT {internal}({','.join(['NULL']*15)})",
                ):
                    with self.assertRaises(Error) as denied:
                        role.execute(sql)
                    self.assertEqual(denied.exception.sqlstate,"42501")
                historical = arguments(source,provider,body,key,event_type,receipt,duplicate=False)
                refused(role,historical,"HSB02")
                foreign = arguments(source,provider,body,key,event_type,receipt)
                foreign[1] = uuid4()
                refused(role,foreign,"HSB02")
                stale = arguments(source,provider,body,key,event_type,receipt)
                stale[12] -= timedelta(seconds=31)
                refused(role,stale,"HSB02")
                changed = arguments(source,provider,body,key,event_type,receipt)
                changed[13] = "other.example.com"
                refused(role,changed,"HSB02")
                changed = arguments(source,provider,body,key,event_type,receipt)
                changed[14] = "e"*64
                refused(role,changed,"HSB02")
                ambiguous = arguments(source,provider,body,key,event_type,receipt)
                ambiguous[5] = body[:-1]+',"x":{"a":1,"a":2}}'
                refused(role,ambiguous,"22023")
                with connection.cursor() as cursor:
                    cursor.execute(f"GRANT EXECUTE ON FUNCTION {wrapper}({signature}) TO PUBLIC")
                try:
                    refused(role,arguments(source,provider,body,key,event_type,receipt),"HSB02")
                finally:
                    with connection.cursor() as cursor:
                        cursor.execute(f"REVOKE ALL ON FUNCTION {wrapper}({signature}) FROM PUBLIC")
            with connect(qa.dsn("inbound"),autocommit=True) as ordinary:
                refused(ordinary,arguments(source,provider,body,key,event_type,receipt),"42501")
            # Historical unbound legacy receipt must not become a bearer
            # origin by supplying a fresh edge nonce after its transaction.
            orphan = uuid4()
            orphan_key = "6424" if provider=="telegram" else "ev_orphan"
            orphan_body = body.replace(key,orphan_key)
            orphan_digest = hashlib.sha256(orphan_body.encode()).digest()
            with connection.cursor() as cursor:
                cursor.execute(
                    """INSERT INTO hookstride_data.inbound_receipts
                       (project_id,source_id,external_id,id,fingerprint,routed)
                       VALUES(%s,%s,%s,%s,%s,0)""",
                    (project.pk,source.pk,orphan_key,orphan,orphan_digest),
                )
            with connect(dsn,autocommit=True) as role:
                refused(role,arguments(source,provider,orphan_body,orphan_key,event_type,orphan),
                        "HSB02")
            # A direct owner origin stamp still needs its current-XID nonce
            # witness; the entire receipt is rolled back at commit.
            fake = uuid4()
            fake_key = "6425" if provider=="telegram" else "ev_unbound"
            fake_body = body.replace(key,fake_key)
            fake_digest = hashlib.sha256(fake_body.encode()).digest()
            with (
                self.assertRaises(DatabaseError) as no_nonce,
                transaction.atomic(),connection.cursor() as cursor,
            ):
                cursor.execute(
                    """INSERT INTO hookstride_data.inbound_receipts
                       (project_id,source_id,external_id,id,fingerprint,routed)
                       VALUES(%s,%s,%s,%s,%s,0)""",
                    (project.pk,source.pk,fake_key,fake,fake_digest),
                )
                cursor.execute(
                    """INSERT INTO hookstride_data.versioned_bearer_receipt_origins(
                       receipt_id,project_id,source_id,external_key,workspace_id,target_id,
                       activation_id,runtime_manifest_digest,edge_profile_sha256,snapshot_sha256,
                       provider,event_type,fingerprint,raw_bytes,first_nonce,first_proof_digest)
                       VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                    (fake,project.pk,source.pk,fake_key,project.account_id,qa.target,activation,
                     qa.manifest,profile,values[3],provider,event_type,fake_digest,
                     len(fake_body.encode()),uuid4(),
                     hashlib.sha256(uuid4().bytes).digest()),
                )
                cursor.execute(
                    "SELECT count(*) FROM hookstride_data.versioned_bearer_receipt_origins "
                    "WHERE receipt_id=%s",(fake,),
                )
                self.assertEqual(cursor.fetchone(),(1,))
            self.assertEqual(no_nonce.exception.__cause__.sqlstate,"HSB02")
            self.assertIn("bearer origin lacks nonce witness",str(no_nonce.exception))
            with connection.cursor() as cursor:
                cursor.execute("SELECT count(*) FROM hookstride_data.inbound_receipts WHERE id=%s",
                               (fake,))
                self.assertEqual(cursor.fetchone(),(0,))
                cursor.execute(
                    """SELECT count(*),count(*) FILTER(WHERE duplicate)
                       FROM hookstride_data.versioned_bearer_edge_nonces WHERE receipt_id=%s""",
                    (receipt,),
                )
                self.assertEqual(cursor.fetchone(),(3,2))
                cursor.execute(
                    """SELECT raw_bytes,fingerprint,runtime_manifest_digest,edge_profile_sha256
                       FROM hookstride_data.versioned_bearer_receipt_origins
                       WHERE receipt_id=%s""",(receipt,),
                )
                self.assertEqual(cursor.fetchone(),(len(body.encode()),fingerprint,qa.manifest,profile))
                cursor.execute(
                    """SELECT DISTINCT runtime_manifest_digest,edge_profile_sha256
                       FROM hookstride_data.versioned_bearer_edge_nonces
                       WHERE receipt_id=%s""",(receipt,),
                )
                self.assertEqual(cursor.fetchall(),[(qa.manifest,profile)])
            with (
                self.assertRaises(DatabaseError),transaction.atomic(),connection.cursor() as cursor,
            ):
                cursor.execute(
                    "DELETE FROM hookstride_data.versioned_bearer_edge_nonces WHERE nonce=%s",
                    (values[10],),
                )
            with (
                self.assertRaises(DatabaseError),transaction.atomic(),connection.cursor() as cursor,
            ):
                cursor.execute(
                    "DELETE FROM hookstride_data.versioned_bearer_receipt_origins "
                    "WHERE receipt_id=%s",
                    (receipt,),
                )
            # An actual source revision change makes the old ciphertext and
            # proof scope unavailable even for a duplicate.
            source.name += " revised"
            source.save(update_fields=["name","updated_at"])
            with connect(dsn,autocommit=True) as role:
                refused(role,arguments(source,provider,body,key,event_type,receipt),"HSB02")
        with connection.cursor() as cursor:
            cursor.execute("SELECT count(*) FROM hookstride_data.versioned_bearer_receipt_origins")
            self.assertEqual(cursor.fetchone(),(2,))
            cursor.execute("SELECT count(*) FROM hookstride_data.versioned_bearer_edge_nonces")
            self.assertEqual(cursor.fetchone(),(6,))
            cursor.execute("SELECT hookstride_data.prune_versioned_bearer_nonces(100)")
            self.assertEqual(cursor.fetchone(),(0,))
            cursor.execute(
                "SELECT count(*) FROM hookstride_data.event_plan_meter_receipts "
                "WHERE project_id=%s",
                (project.pk,),
            )
            self.assertEqual(cursor.fetchone(),(0,))
            cursor.execute(
                "SELECT count(*) FROM hookstride_data.events WHERE project_id=%s",(project.pk,),
            )
            self.assertEqual(cursor.fetchone(),(0,))

    def _exercise_full_paid_family(self,qa,manifest,plan,selection,usd_cents,provider_id):
        from datetime import timedelta
        from decimal import Decimal
        from unittest.mock import patch
        from uuid import uuid4

        from django.utils import timezone
        from psycopg import connect

        from apps.billing.custom_runtime import activate_paid_custom_period
        from apps.billing.event_plan_free import free_period_runtime_ready
        from apps.billing.event_plan_runtime import activate_paid_event_plan
        from apps.billing.go_escrow import GoEscrowConflict, upgrade_free_to_team
        from apps.billing.models import (
            CustomCheckoutPolicy,
            CustomCheckoutQuote,
            CustomWorkspacePeriod,
            EventPlanCheckoutPolicy,
            EventPlanCheckoutQuote,
            EventPlanFreePeriod,
            EventPlanPurchase,
        )
        from apps.billing.operational_readiness import operational_evidence
        from apps.billing.payment_sandbox_evidence import verify_existing_sandbox_payment
        from apps.billing.pricing_preview_api import pricing_catalog_revision
        from apps.billing.renewal import checkout_integration_identity
        from apps.billing.usd_fx import FX_NAME
        from apps.billing.usd_pricing import RateObservation
        from apps.billing.views import _reconcile_verified_payment
        from apps.controlplane.go_versioned_project_commission import (
            _prepare_versioned_workspace_configuration_locked,
            bootstrap_pristine_versioned_free,
        )
        from apps.controlplane.models import BillingRecord
        from apps.controlplane.passwordless import verified_user
        from apps.webhooks.models import APIKey, Endpoint
        from tests.project_fixtures import create_test_project
        from tests.test_billing_payment_intents import client_for, initialize

        owner=verified_user(
            email=f"full-billing-{plan}@example.invalid",workspace_name=f"Full QA {plan}",
        )
        project=create_test_project(owner)
        workspace=project.account_id
        endpoint=Endpoint.objects.create(
            project=project,name="Disposable full QA receiver",url="https://example.com/full-qa",
        )
        _,raw=APIKey.issue(project=project,name="Disposable full QA write")
        with connection.cursor() as cursor:
            cursor.execute(
                """INSERT INTO hookstride_data.projects
                   (id,active,environment,monthly_limit,config_expires_at)
                   VALUES(%s,false,'production',0,TIMESTAMPTZ '1970-01-01 00:00:00+00')""",
                (project.pk,),
            )
        if plan=="flex":
            self.assertFalse(free_period_runtime_ready(workspace,qa.target,manifest))
        qa.observe_roles()
        qa.observe_private_wire()
        qa.observe_hold_notice()
        with qa.observed_mtls_edge():
            evidence=operational_evidence(workspace,qa.target,manifest)
            self.assertTrue(evidence.role_and_source_ready,evidence.missing)
            self.assertTrue(free_period_runtime_ready(workspace,qa.target,manifest))
            output=StringIO()
            call_command(
                "inspect_versioned_billing_qa_readiness",
                database_name=connection.settings_dict["NAME"],
                workspace=str(workspace),target=str(qa.target),
                runtime_manifest=manifest,stdout=output,
            )
            inspected=json.loads(output.getvalue())
            self.assertTrue(inspected["role_and_source_ready"])
            self.assertTrue(inspected["free_preflight_ready"])
            self.assertFalse(inspected["paid_activation"])
            self.assertEqual(inspected["missing_components"],[])
            cfg=connection.settings_dict
            owner_dsn=make_conninfo(
                host=cfg["HOST"],port=cfg["PORT"],dbname=cfg["NAME"],
                user=cfg["USER"],password=cfg["PASSWORD"],sslmode="disable",
            )
            with connect(owner_dsn,autocommit=True) as target:
                role_args={
                    "worker_login":qa.roles["replay_worker"],"legacy_login":qa.legacy,
                    "publisher_login":qa.roles["replay_publisher"],
                    "delivery_key":b"d"*32,"inbound_key":b"i"*32,
                }
                self.assertEqual(bootstrap_pristine_versioned_free(
                    target,workspace_id=workspace,expected_target_id=qa.target,
                    runtime_manifest_digest=manifest,**role_args,
                ),"activated")
                free=EventPlanFreePeriod.objects.get(workspace_id=workspace)
                self.assertEqual(free.units,50000)
                if plan=="flex":
                    self._exercise_metered_source_shape_guard(owner,project)
                with self.assertRaisesRegex(GoEscrowConflict,"Event plan authority requires"):
                    upgrade_free_to_team(
                        target,workspace_id=workspace,allocation_id=uuid4(),scope=[project.pk],
                    )
                env={
                    "HOOKSTRIDE_NEW_PROJECT_ROUTER_DSN":qa.dsn("router"),
                    "HOOKSTRIDE_NEW_PROJECT_OUTBOUND_DSN":qa.dsn("outbound"),
                    "HOOKSTRIDE_NEW_PROJECT_TOKEN":raw,
                    "HOOKSTRIDE_NEW_PROJECT_DESTINATION":str(endpoint.pk),
                }
                qa.go_test("TestVersionedNewProjectCommissionHTTPS",env)
                with connection.cursor() as cursor:
                    cursor.execute(
                        "SELECT consumed FROM hookstride_data.event_plan_meter_lots "
                        "WHERE free_period_id=%s",(free.pk,),
                    )
                    self.assertEqual(cursor.fetchone(),(1,))
                # Real owner/API consent and provider verification flow;
                # only bounded synthetic FX and external provider I/O are mocked.
                sandbox_reference=f"synthetic-full-runtime-qa-sandbox-{plan}-20261228"
                sandbox_payment={
                    "reference":sandbox_reference,"id":provider_id,"status":"success",
                    "domain":"test","amount":usd_cents*10,"currency":"GHS",
                    "paid_at":(timezone.now()-timedelta(minutes=1)).isoformat(),
                }
                with patch(
                    "apps.billing.payment_sandbox_evidence._fetch_test_payment",
                    return_value=sandbox_payment,
                ):
                    sandbox=verify_existing_sandbox_payment(sandbox_reference,usd_cents*10,manifest)
                now=timezone.now()
                policy_model=CustomCheckoutPolicy if plan=="custom" else EventPlanCheckoutPolicy
                policy_model.objects.create(
                    **({} if plan=="custom" else {"plan_code":plan}),
                    revision=1,approval_reference=f"synthetic-full-runtime-qa-{plan}",
                    approved_at=now,effective_from=now,effective_until=now+timedelta(hours=1),
                    catalog_revision=pricing_catalog_revision(),terms_version="full-runtime-qa",
                    settlement_currency="GHS",fx_source=FX_NAME,tax_mode="included_as_quoted",
                    integration_identity=checkout_integration_identity(),
                    runtime_manifest_digest=manifest,gateway_domain="test",sandbox_evidence=sandbox,
                )
                client=client_for(owner)
                prefix=f"/control/v2/projects/{project.pk}/billing/"
                preview=client.post(
                    prefix+"pricing-preview/",selection,
                    format="json",secure=True,
                )
                self.assertEqual(preview.status_code,200,preview.data)
                api_module="custom_checkout_api" if plan=="custom" else "event_plan_api"
                checkout_path="custom/" if plan=="custom" else "event-plans/"
                with (
                    patch(f"apps.billing.{api_module}.observed_rate",
                          return_value=RateObservation(Decimal("10"),timezone.now())),
                    patch(f"apps.billing.{api_module}._paystack",
                          side_effect=initialize) as provider,
                ):
                    quote=client.post(
                        prefix+checkout_path+"quote/",{"preview_quote":preview.data["quote"]},
                        format="json",secure=True,
                    )
                    self.assertEqual(quote.status_code,201,quote.data)
                    self.assertEqual(quote.data["amount_usd_cents"],usd_cents)
                    self.assertEqual(quote.data["amount_minor"],usd_cents*10)
                    self.assertEqual(quote.data["gateway_domain"],"test")
                    consent={
                        "quote_id":quote.data["quote_id"],"terms_digest":quote.data["terms_digest"],
                        "terms_version":quote.data["terms_version"],
                        "expected_amount_minor":usd_cents*10,
                        "currency":"GHS","accepted":True,
                    }
                    key=str(uuid4())
                    initial=client.post(
                        prefix+checkout_path+"payment-intent/",consent,format="json",secure=True,
                        HTTP_IDEMPOTENCY_KEY=key,
                    )
                    self.assertEqual(initial.status_code,201,initial.data)
                    duplicate=client.post(
                        prefix+checkout_path+"payment-intent/",consent,format="json",secure=True,
                        HTTP_IDEMPOTENCY_KEY=key,
                    )
                    self.assertEqual(duplicate.data,initial.data)
                    provider.assert_called_once()
                charge=BillingRecord.objects.get(external_id=initial.data["reference"])
                quote_model=CustomCheckoutQuote if plan=="custom" else EventPlanCheckoutQuote
                quote=quote_model.objects.get(intent__charge=charge)
                payment={
                    "reference":charge.external_id,"amount":charge.amount_minor,
                    "currency":charge.currency,"status":"success","domain":"test",
                    "paid_at":quote.intent.created_at.isoformat(),
                }
                prior_status=charge.status
                with patch(
                    "apps.billing.views._paystack",return_value=dict(payment,domain="live"),
                ):
                    self.assertEqual(_reconcile_verified_payment(charge.external_id),"mismatch")
                charge.refresh_from_db()
                self.assertEqual(charge.status,prior_status)
                with patch("apps.billing.views._paystack",return_value=payment):
                    self.assertEqual(_reconcile_verified_payment(charge.external_id),"succeeded")
                    self.assertEqual(_reconcile_verified_payment(charge.external_id),"already")
                purchase_model=CustomWorkspacePeriod if plan=="custom" else EventPlanPurchase
                purchase=purchase_model.objects.get(record=charge)
                self.assertIsNone(purchase.starts_at if plan=="custom" else purchase.activated_at)
                self.assertEqual(purchase.credit_units,selection["event_units"])

                def prepare(wid,tid,expected_manifest):
                    self.assertEqual((wid,tid,expected_manifest),(workspace,qa.target,manifest))
                    _prepare_versioned_workspace_configuration_locked(
                        target,workspace_id=wid,expected_target_id=tid,**role_args,
                    )

                if plan=="custom":
                    activate_paid_custom_period(
                        workspace_id=workspace,period_id=purchase.pk,target_id=qa.target,
                        prepare_delivery=prepare,
                    )
                    purchase.refresh_from_db()
                    self.assertIsNotNone(purchase.starts_at)
                    self.assertEqual(purchase.ends_at-purchase.starts_at,timedelta(days=30))
                else:
                    purchase=activate_paid_event_plan(
                        workspace_id=workspace,purchase_id=purchase.pk,target_id=qa.target,
                        prepare_delivery=prepare,
                    )
                    self.assertIsNotNone(purchase.activated_at)
                    if plan=="team":
                        self.assertEqual(
                            purchase.period_ends_at-purchase.activated_at,timedelta(days=30),
                        )
                    else:
                        self.assertIsNone(purchase.period_ends_at)
                qa.go_test("TestVersionedNewProjectCommissionHTTPS",{
                    **env,"HOOKSTRIDE_NEW_PROJECT_MODE":"funded-flex",
                })
                with connection.cursor() as cursor:
                    cursor.execute(
                        "SELECT consumed,sealed_at IS NOT NULL FROM "
                        "hookstride_data.event_plan_meter_lots "
                        "WHERE free_period_id=%s",(free.pk,),
                    )
                    self.assertEqual(cursor.fetchone(),(1,True))
                    if plan=="custom":
                        cursor.execute(
                            "SELECT allocated,consumed FROM hookstride_data.custom_period_grants "
                            "WHERE period_id=%s",(purchase.pk,),
                        )
                    else:
                        cursor.execute(
                            "SELECT allocated,consumed FROM hookstride_data.event_plan_meter_lots "
                            "WHERE purchase_id=%s",(purchase.pk,),
                        )
                    self.assertEqual(cursor.fetchone(),(selection["event_units"],1))
                balance=client.get(prefix+"versioned-balance/",secure=True)
                self.assertEqual(balance.status_code,200,balance.data)
                self.assertEqual(balance.data["plan"],plan)
                self.assertTrue(balance.data["runtime_available"])
                self.assertEqual(
                    balance.data["balances"][0]["remaining"],selection["event_units"]-1,
                )
                self.assertEqual(balance.data["balances"][0]["rollover"],plan=="flex")
                self.assertEqual(
                    balance.data["project_limit"],{"flex":3,"team":10,"custom":15}[plan],
                )
                self.assertEqual(
                    balance.data["retention_days"],{"flex":30,"team":90,"custom":120}[plan],
                )
                if plan=="custom":
                    self.assertEqual(balance.data["delivery_capacity_per_second"],100)
                allowance_path=f"/control/v2/projects/{project.pk}/allowance/"
                with patch(
                    "apps.projects.api_views.observe_current_workspace",
                    side_effect=AssertionError(
                        "versioned authority must not use legacy observation",
                    ),
                ):
                    allowance=client.get(allowance_path,secure=True)
                self.assertEqual(allowance.status_code,200,allowance.data)
                self.assertEqual(allowance["Cache-Control"],"private, no-store")
                data=allowance.data["allowance"]
                self.assertEqual(data["schema_version"],2)
                self.assertEqual(data["effective_plan"],plan)
                self.assertIsNone(data["event_quota"])
                self.assertIsNone(data["workspace_monthly_events"])
                self.assertIsNone(data["events_remaining"])
                self.assertEqual(data["versioned_balance"]["balances"],balance.data["balances"])
                self.assertIsNotNone(data["versioned_balance"]["observed_at"])
                self.assertTrue(data["versioned_balance"]["runtime_available"])
                from apps.support.billing_context import verified_read_reply

                support_reply,_=verified_read_reply(
                    "How many credits remain?",project,owner,
                )
                self.assertIn("64 KiB payload units",support_reply)
                self.assertIn(f"{selection['event_units']-1:,}",support_reply)
                self.assertNotIn("No configured event cap",support_reply)
                overview=client.get(prefix,secure=True)
                self.assertEqual(overview.status_code,200,overview.data)
                self.assertEqual(overview.data["billing_authority"],"versioned")
                self.assertFalse(overview.data["legacy_checkout_available"])
                self.assertIsNone(overview.data["subscription"])
                self.assertIsNone(overview.data["workspace_downgrade"])
                self.assertEqual(overview.data["plans"],{})
                self.assertEqual(
                    overview.data["workspace_allowance"]["versioned_balance"]["balances"],
                    balance.data["balances"],
                )
                self.assertEqual(
                    client.delete(prefix+"workspace-team-renewal/",secure=True).status_code,409,
                )
                self.assertEqual(
                    client.post(prefix+"workspace-downgrade/",{
                        "confirm":True,"target_plan":"free",
                        "expected_paid_until":timezone.now().isoformat(),
                    },format="json",secure=True).status_code,409,
                )
                foreign_owner=verified_user(
                    email=f"foreign-allowance-{plan}@example.invalid",
                    workspace_name=f"Foreign QA {plan}",
                )
                foreign=client_for(foreign_owner).get(allowance_path,secure=True)
                self.assertIn(foreign.status_code,{403,404})
                self.assertNotIn("allowance",foreign.data)
                # A real second restricted TLS session holds the same
                # workspace advisory lock. A busy read must not show zero or
                # fall back to a schema-1 Free/Team balance.
                with connect(qa.dsn("router"),autocommit=True) as blocker,blocker.transaction():
                    blocker.execute(
                        "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
                        (f"hookstride-go-escrow:{workspace}",),
                    )
                    busy=client.get(allowance_path,secure=True)
                    self.assertEqual(busy.status_code,503,busy.data)
                    self.assertFalse(busy.data["allowance"]["versioned_balance"]["available"])
                    self.assertIsNone(busy.data["allowance"]["events_remaining"])
                self._exercise_paid_refund_lifecycle(
                    qa,workspace,project,plan,purchase,charge,payment,env,client,prefix,prepare,
                )

    def _exercise_paid_refund_lifecycle(
        self,qa,workspace,project,plan,purchase,charge,payment,env,client,prefix,prepare,
    ):
        from decimal import Decimal
        from unittest.mock import patch
        from uuid import uuid4

        from django.utils import timezone

        from apps.billing.event_plan_runtime import activate_paid_event_plan
        from apps.billing.models import EventPlanCheckoutQuote, EventPlanPurchase
        from apps.billing.refunds import reconcile_paystack_refund
        from apps.billing.usd_pricing import RateObservation
        from apps.billing.views import _reconcile_verified_payment
        from apps.controlplane.models import BillingRecord, BillingRefund
        from tests.test_billing_payment_intents import initialize

        residual=None
        if plan in {"flex","team"}:
            # Reuse the separately approved exact Flex policy. Both an
            # existing Flex workspace and Team can buy another prepaid lot.
            preview=client.post(
                prefix+"pricing-preview/",{"plan":"flex","event_units":25000},
                format="json",secure=True,
            )
            self.assertEqual(preview.status_code,200,preview.data)
            with (
                patch("apps.billing.event_plan_api.observed_rate",
                      return_value=RateObservation(Decimal("10"),timezone.now())),
                patch("apps.billing.event_plan_api._paystack",side_effect=initialize) as provider,
            ):
                q=client.post(
                    prefix+"event-plans/quote/",{"preview_quote":preview.data["quote"]},
                    format="json",secure=True,
                )
                self.assertEqual(q.status_code,201,q.data)
                self.assertEqual(q.data["amount_minor"],5000)
                consent={
                    "quote_id":q.data["quote_id"],"terms_digest":q.data["terms_digest"],
                    "terms_version":q.data["terms_version"],"expected_amount_minor":5000,
                    "currency":"GHS","accepted":True,
                }
                additional=client.post(
                    prefix+"event-plans/payment-intent/",consent,format="json",secure=True,
                    HTTP_IDEMPOTENCY_KEY=str(uuid4()),
                )
                self.assertEqual(additional.status_code,201,additional.data)
                provider.assert_called_once()
            residual_charge=BillingRecord.objects.get(external_id=additional.data["reference"])
            quote=EventPlanCheckoutQuote.objects.get(intent__charge=residual_charge)
            with patch("apps.billing.views._paystack",return_value={
                "reference":residual_charge.external_id,"amount":5000,"currency":"GHS",
                "status":"success","domain":"test","paid_at":quote.intent.created_at.isoformat(),
            }):
                self.assertEqual(
                    _reconcile_verified_payment(residual_charge.external_id),"succeeded",
                )
            residual=EventPlanPurchase.objects.get(record=residual_charge)
            residual=activate_paid_event_plan(
                workspace_id=workspace,purchase_id=residual.pk,target_id=qa.target,
                prepare_delivery=prepare,
            )
            self.assertIsNone(residual.period_ends_at)
            # No reset, repricing or additive project allowance.
            before=client.get(prefix+"versioned-balance/",secure=True)
            self.assertEqual(before.data["plan"],plan)
            self.assertEqual(before.data["project_limit"],3 if plan=="flex" else 10)
            self.assertEqual(
                sorted(row["remaining"] for row in before.data["balances"]),
                sorted([purchase.credit_units-1,25000]),
            )

        provider_id={"flex":812001,"team":812002,"custom":812003}[plan]
        refund_ref=f"synthetic-full-qa-refund-{plan}"
        refund_status="pending"

        def provider_refund(path):
            if path.startswith("/transaction/verify/"):
                return {**payment,"id":provider_id}
            self.assertEqual(path,f"/refund?transaction={provider_id}")
            return [{
                "id":provider_id+1000,"transaction":provider_id,"reference":refund_ref,
                "amount":charge.amount_minor,"currency":"GHS","status":refund_status,
            }]

        def refund():
            return reconcile_paystack_refund(
                reference=charge.external_id,refund_reference=refund_ref,
                amount_minor=charge.amount_minor,currency="GHS",
            )

        with patch("apps.billing.views._paystack",return_value={
            **payment,"id":provider_id,"domain":"live",
        }) as wrong_mode:
            self.assertEqual(refund(),"mismatch")
            wrong_mode.assert_called_once()
        self.assertFalse(BillingRefund.objects.filter(billing_record=charge).exists())
        with patch("apps.billing.views._paystack",side_effect=provider_refund):
            self.assertEqual(refund(),"pending")
            purchase.refresh_from_db()
            self.assertIsNone(purchase.revoked_at)
            refund_status="processed"
            self.assertEqual(refund(),"processed")
            self.assertEqual(refund(),"already")
        charge.refresh_from_db()
        purchase.refresh_from_db()
        self.assertEqual(charge.status,BillingRecord.Status.REFUNDED)
        self.assertIsNotNone(purchase.revoked_at)
        self.assertEqual(BillingRefund.objects.filter(billing_record=charge).count(),1)
        with transaction.atomic(durable=True),connection.cursor() as cursor:
            if plan=="custom":
                for _ in range(2):
                    cursor.execute(
                        "SELECT hookstride_data.custom_reconcile_stopped_period(%s,%s)",
                        (purchase.pk,workspace),
                    )
                    self.assertEqual(cursor.fetchone(),(1,))
                cursor.execute(
                    "SELECT consumed,sealed_at IS NOT NULL FROM "
                    "hookstride_data.custom_period_grants "
                    "WHERE period_id=%s",(purchase.pk,),
                )
            else:
                cursor.execute(
                    "SELECT lot_id FROM hookstride_data.event_plan_meter_lots WHERE purchase_id=%s",
                    (purchase.pk,),
                )
                lot=cursor.fetchone()[0]
                for _ in range(2):
                    cursor.execute(
                        "SELECT hookstride_data.reconcile_event_plan_lot(%s,%s,%s)",
                        (workspace,qa.target,lot),
                    )
                    self.assertEqual(cursor.fetchone(),("revoked",))
                cursor.execute(
                    "SELECT consumed,sealed_at IS NOT NULL FROM "
                    "hookstride_data.event_plan_meter_lots "
                    "WHERE lot_id=%s",(lot,),
                )
            self.assertEqual(cursor.fetchone(),(1,True))
            # Previously accepted events remain stored/funded; the refund
            # does not erase or reprice them.
            cursor.execute(
                "SELECT count(*) FROM hookstride_data.events WHERE project_id=%s",(project.pk,),
            )
            self.assertEqual(cursor.fetchone(),(2,))
        if residual is not None:
            after=client.get(prefix+"versioned-balance/",secure=True)
            self.assertEqual(after.data["plan"],"flex")
            self.assertEqual(after.data["project_limit"],3)
            self.assertTrue(after.data["runtime_available"])
            self.assertEqual(len(after.data["balances"]),1)
            self.assertEqual(after.data["balances"][0]["remaining"],25000)
            self.assertTrue(after.data["balances"][0]["rollover"])
            allowance=client.get(f"/control/v2/projects/{project.pk}/allowance/",secure=True)
            self.assertEqual(allowance.status_code,200,allowance.data)
            self.assertEqual(allowance.data["allowance"]["effective_plan"],"flex")
            self.assertEqual(
                allowance.data["allowance"]["versioned_balance"]["balances"],
                after.data["balances"],
            )
            qa.go_test("TestVersionedNewProjectCommissionHTTPS",{
                **env,"HOOKSTRIDE_NEW_PROJECT_MODE":"funded-residual",
            })
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT allocated,consumed,sealed_at FROM "
                    "hookstride_data.event_plan_meter_lots "
                    "WHERE purchase_id=%s",(residual.pk,),
                )
                self.assertEqual(cursor.fetchone(),(25000,1,None))
        else:
            qa.go_test("TestVersionedNewProjectCommissionHTTPS",{
                **env,"HOOKSTRIDE_NEW_PROJECT_MODE":"blocked-after-refund",
            })
            after=client.get(prefix+"versioned-balance/",secure=True)
            self.assertFalse(after.data["runtime_available"])
            self.assertIsNone(after.data["plan"])
            allowance=client.get(f"/control/v2/projects/{project.pk}/allowance/",secure=True)
            self.assertEqual(allowance.status_code,503,allowance.data)
            self.assertEqual(allowance.data["allowance"]["schema_version"],2)
            self.assertIsNone(allowance.data["allowance"]["effective_plan"])
            self.assertIsNone(allowance.data["allowance"]["workspace_monthly_events"])
            self.assertIsNone(allowance.data["allowance"]["versioned_balance"]["balances"])
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT count(*) FROM hookstride_data.events WHERE project_id=%s",(project.pk,),
                )
                self.assertEqual(cursor.fetchone(),(2,))

    def _exercise_metered_source_shape_guard(self,owner,project):
        from django.db import DatabaseError
        from psycopg import connect
        from rest_framework.exceptions import ValidationError

        from apps.controlplane.passwordless import verified_user
        from apps.ingress.models import IncomingSource
        from apps.ingress.versioned_admission import (
            require_versioned_source_shape,
            versioned_native_setup_catalog,
        )
        from apps.webhooks.models import Project
        from tests.project_fixtures import create_test_project
        from tests.test_billing_payment_intents import client_for

        paused=IncomingSource.objects.create(
            project=project,provider="telegram",go_managed=True,name="Paused unsupported shape",
            signing_secret="synthetic-paused-tls-bearer",is_active=False,
        )
        self.assertEqual(
            versioned_native_setup_catalog(project,["custom","telegram","chargebee"]),
            {"available":["custom"],"unavailable":["telegram","chargebee"],
             "reason":"verified_metered_source_shape_required"},
        )
        with self.assertRaises(ValidationError),transaction.atomic():
            require_versioned_source_shape(project,"telegram",True,"rules","")
        # The normal signed-in resume route reports incompatibility before
        # credential checks or any remote setup request.
        path=f"/control/v2/projects/{project.pk}/incoming/sources/{paused.pk}/lifecycle/"
        client=client_for(owner)
        response=client.patch(path,{"is_active":True},format="json",secure=True)
        self.assertEqual(response.status_code,400,response.data)
        self.assertIn("provider",response.data)
        with self.assertRaises(DatabaseError) as refused,transaction.atomic():
            IncomingSource.objects.filter(pk=paused.pk).update(is_active=True)
        self.assertEqual(refused.exception.__cause__.sqlstate,"HSB02")
        paused.refresh_from_db()
        self.assertFalse(paused.is_active)

        # The receipt's exact provider is stamped at INSERT, independently
        # of caller input. A direct versioned receipt cannot be committed
        # without its current origin+nonce even if funding verification is
        # still deferred; changing the source afterwards cannot launder it.
        for change_source in (False,True):
            with (
                self.assertRaises(DatabaseError) as missing, transaction.atomic(),
                connection.cursor() as cursor,
            ):
                cursor.execute(
                    """INSERT INTO hookstride_data.inbound_receipts(
                        project_id,source_id,external_id,fingerprint,routed,
                        versioned_bearer_provider)
                       VALUES(%s,%s,'missing-proof',sha256(convert_to('synthetic','UTF8')),0,NULL)
                       RETURNING versioned_bearer_provider""",
                    (project.pk,paused.pk),
                )
                self.assertEqual(cursor.fetchone(),("telegram",))
                if change_source:
                    IncomingSource.objects.filter(pk=paused.pk).update(provider="custom")
                cursor.execute(
                    "SET CONSTRAINTS "
                    "hookstride_data.require_versioned_bearer_receipt_origin IMMEDIATE",
                )
            self.assertEqual(missing.exception.__cause__.sqlstate,"HSB02")
            self.assertIn("versioned bearer receipt lacks current proof",str(missing.exception))
        with self.assertRaises(DatabaseError) as unstamped,transaction.atomic():
            IncomingSource.objects.filter(pk=paused.pk).update(provider="custom")
            with connection.cursor() as cursor:
                cursor.execute(
                    """INSERT INTO hookstride_data.inbound_receipts(
                         project_id,source_id,external_id,fingerprint,routed)
                       VALUES(%s,%s,'missing-proof',sha256(convert_to('synthetic','UTF8')),0)
                       RETURNING versioned_bearer_provider""",
                    (project.pk,paused.pk),
                )
                self.assertEqual(cursor.fetchone(),(None,))
                IncomingSource.objects.filter(pk=paused.pk).update(provider="telegram")
                cursor.execute(
                    "SET CONSTRAINTS "
                    "hookstride_data.require_versioned_bearer_receipt_origin IMMEDIATE",
                )
        self.assertEqual(unstamped.exception.__cause__.sqlstate,"HSB02")
        self.assertIn("versioned bearer receipt lacks provider stamp",str(unstamped.exception))
        with (
            self.assertRaises(DatabaseError) as immutable, transaction.atomic(),
            connection.cursor() as cursor,
        ):
            cursor.execute(
                """INSERT INTO hookstride_data.inbound_receipts(
                     project_id,source_id,external_id,fingerprint,routed)
                   VALUES(%s,%s,'missing-proof',sha256(convert_to('synthetic','UTF8')),0)
                   RETURNING id""",
                (project.pk,paused.pk),
            )
            receipt_id=cursor.fetchone()[0]
            cursor.execute(
                "UPDATE hookstride_data.inbound_receipts "
                "SET versioned_bearer_provider=NULL WHERE id=%s",
                (receipt_id,),
            )
        self.assertEqual(immutable.exception.__cause__.sqlstate,"HSB02")
        self.assertIn("bearer receipt provider immutable",str(immutable.exception))
        paused.refresh_from_db()
        self.assertEqual(paused.provider,"telegram")
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT count(*) FROM hookstride_data.inbound_receipts WHERE source_id=%s",
                (paused.pk,),
            )
            self.assertEqual(cursor.fetchone(),(0,))

        # No commercial source quantity gate. An actual supported body-bound
        # managed source and multiple connections to that provider still work.
        supported=[
            IncomingSource.objects.create(
                project=project,provider="custom",go_managed=True,name=f"Supported fixture {index}",
                signing_secret=f"synthetic-managed-body-bound-{index}",is_active=True,
            )
            for index in range(2)
        ]
        self.assertEqual(IncomingSource.objects.filter(
            project=project,is_active=True,provider="custom",
        ).count(),2)
        # A competing paid activation holds this exact advisory key. A new
        # source mutation cannot pass using a pre-transition snapshot.
        cfg=connection.settings_dict
        dsn=make_conninfo(
            host=cfg["HOST"],port=cfg["PORT"],dbname=cfg["NAME"],
            user=cfg["USER"],password=cfg["PASSWORD"],sslmode="disable",
        )
        with connect(dsn,autocommit=True) as competing,competing.transaction():
            competing.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended('hookstride-go-escrow:'||%s,0))",
                (str(project.account_id),),
            )
            with self.assertRaises(DatabaseError) as refused,transaction.atomic():
                IncomingSource.objects.filter(pk=supported[0].pk).update(reference_path="")
            self.assertEqual(refused.exception.__cause__.sqlstate,"HSB02")
        IncomingSource.objects.filter(pk__in=[row.pk for row in supported]).update(is_active=False)
        IncomingSource.objects.filter(pk__in=[paused.pk,*[row.pk for row in supported]]).delete()
        # Direct project reactivation must not bypass the source guard.
        dormant=Project.objects.create(
            account_id=project.account_id,name="Dormant incompatible source",
            slug="dormant-incompatible-source",is_active=False,
        )
        dormant_source=IncomingSource.objects.create(
            project=dormant,provider="telegram",go_managed=True,name="Dormant bearer shape",
            signing_secret="synthetic-dormant-tls-bearer",is_active=True,
        )
        with self.assertRaises(DatabaseError) as refused,transaction.atomic():
            Project.objects.filter(pk=dormant.pk).update(is_active=True)
        self.assertEqual(refused.exception.__cause__.sqlstate,"HSB02")
        dormant.refresh_from_db()
        self.assertFalse(dormant.is_active)
        dormant_source.delete()
        dormant.delete()

        # A never-versioned workspace retains its existing provider setup.
        legacy_owner=verified_user(
            email="legacy-meter-shape@example.invalid",workspace_name="Legacy source shape",
        )
        legacy=create_test_project(legacy_owner)
        legacy_source=IncomingSource.objects.create(
            project=legacy,provider="telegram",go_managed=True,name="Legacy bearer shape",
            signing_secret="synthetic-legacy-tls-bearer",is_active=True,
        )
        self.assertTrue(legacy_source.is_active)
        self.assertIsNone(versioned_native_setup_catalog(legacy,["telegram"]))
