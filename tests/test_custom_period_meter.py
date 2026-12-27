"""Synthetic same-database paid Custom meter proof, not live checkout readiness."""
import os
import subprocess
from decimal import Decimal
from pathlib import Path
from unittest import skipUnless
from unittest.mock import patch
from uuid import uuid4

from django.db import DatabaseError, connection, transaction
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


class CustomDebitRuntimeTests(checkout.CustomCheckoutAuthorityTests):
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
            cursor.execute(Path("dataplane/custom_period_foundation.sql").read_text())
            cursor.execute(Path("dataplane/custom_period_meter.sql").read_text())
            cursor.execute(
                "SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton",
            )
            target = cursor.fetchone()[0]
            cursor.execute("INSERT INTO hookstride_data.projects(id) VALUES(%s)", (project,))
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
        with connection.cursor() as cursor:
            cursor.execute("SET CONSTRAINTS wh_custom_paid_clock_target_witness, "
                           "wh_custom_escrow_target_witness, "
                           "hookstride_data.custom_target_publication_witness IMMEDIATE")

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
                   VALUES(%s,%s,%s,%s,jsonb_build_array(jsonb_build_object('id',%s::text)))""",
                (project, "versioned-outbound" if no_key else str(destination),
                 key, fingerprint, event),
            )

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
                self.assertEqual(debit(cursor,event,key,fingerprint,size), units)
                self.assertEqual(debit(cursor,event,key,fingerprint,42), units)
            accepted.append((event,key,fingerprint,size,units))
        internal_event=uuid4()
        internal_fingerprint=os.urandom(32)
        with transaction.atomic(), connection.cursor() as cursor:
            create_accepted(cursor,internal_event,str(internal_event),internal_fingerprint,no_key=True)
            self.assertEqual(debit(
                cursor,internal_event,str(internal_event),internal_fingerprint,20,no_key=True,
            ),1)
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
            self.assertEqual(debit(cursor,bad_event,bad_key,bad_fingerprint,65537),2)
            raise RuntimeError("synthetic acceptance transaction failed")
        self.assertEqual(consumed(),12)
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT EXISTS(SELECT FROM hookstride_data.events WHERE id=%s)", (bad_event,),
            )
            self.assertFalse(cursor.fetchone()[0])
        # Current source stop blocks new debit although funded receipt survives.
        request_custom_seal(workspace_id=workspace, period_id=period.pk)
        with (self.assertRaises(DatabaseError) as denied, transaction.atomic(),
              connection.cursor() as cursor):
            create_accepted(cursor,bad_event,bad_key,bad_fingerprint)
            debit(cursor,bad_event,bad_key,bad_fingerprint,1)
        self.assertEqual(denied.exception.__cause__.sqlstate,"HSB02")
        self.assertEqual(consumed(),12)
        with connection.cursor() as cursor:
            self.assertEqual(debit(cursor,event,key,fingerprint,size),units)
