"""Actual disposable source and target project commissioning, no live writes."""

import os
import subprocess
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from django.db import DatabaseError, connection, transaction
from psycopg import Error, connect
from psycopg.conninfo import make_conninfo

from apps.billing.event_plan_runtime import activate_paid_event_plan
from apps.billing.models import WorkspaceGoAllocation
from apps.controlplane.go_fleet_commission import commission_workspace
from apps.webhooks.models import APIKey, Endpoint, Project
from tests.test_event_plan_meter_foundation import ROOT, EventPlanMeterFoundationTests


class VersionedProjectCommissionTests(EventPlanMeterFoundationTests):
    def test_actual_new_project_config_then_roster_and_mixed_https(self):
        worker, legacy, publisher = (
            "versioned_fleet_worker",
            "versioned_fleet_legacy",
            "versioned_fleet_publisher",
        )
        roles = (
            worker,
            legacy,
            publisher,
            "event_plan_router_fixture",
            "event_plan_outbound_fixture",
        )
        with connection.cursor() as cursor:
            for filename in (
                "paid_pending_publisher_draft.sql",
                "delivery_claim_authority_draft.sql",
                "delivery_retention_authority.sql",
                "versioned_outbound_acceptance_witness.sql",
                "polling_control_authority.sql",
                "polling_runtime_authority.sql",
                "polling_role_readiness.sql",
                "polling_lease_schema.sql",
                "polling_leases.sql",
                "polling_projection.sql",
                "event_plan_polling.sql",
                "event_plan_holds.sql",
                "event_plan_outbound_acceptance.sql",
                "event_plan_funded_retention.sql",
                "event_plan_inbound_acceptance.sql",
                "event_plan_inbound_holds.sql",
                "versioned_billing_router.sql",
                "versioned_billing_role_heartbeat.sql",
                "versioned_delivery_project_commission.sql",
            ):
                cursor.execute((ROOT / "dataplane" / filename).read_text())
            for login in roles:
                cursor.execute(
                    f"CREATE ROLE {login} LOGIN NOINHERIT PASSWORD 'synthetic-new-project'"
                )
                cursor.execute(f"GRANT USAGE ON SCHEMA hookstride_data TO {login}")
            cursor.execute(
                "GRANT EXECUTE ON FUNCTION hookstride_data.prune_commissioned_history(uuid) "
                f"TO {worker}"
            )
            cursor.execute(
                "INSERT INTO hookstride_data.compatible_delivery_logins VALUES(%s::regrole::oid)",
                (worker,),
            )
        try:
            self._exercise_commission(worker, legacy, publisher)
        finally:
            with connection.cursor() as cursor:
                for login in roles:
                    cursor.execute(f"DROP OWNED BY {login}")
                    cursor.execute(f"DROP ROLE {login}")

    def _exercise_commission(self, worker, legacy, publisher):
        # Existing legacy history is real and reconciled; never allocate a
        # new legacy grant merely to express the versioned delivery handoff.
        _, old = self.legacy_balance(settled=True)
        original = self.project
        original.refresh_from_db()
        if original.django_admission_epoch is None:
            original.django_admission_epoch = uuid4()
            original.save(update_fields=["django_admission_epoch"])
        with connection.cursor() as cursor:
            cursor.execute(
                "UPDATE hookstride_data.projects SET delivery_publisher_login=%s::regrole::oid "
                "WHERE id=%s",
                (publisher, original.pk),
            )
            cursor.execute(
                "SELECT hookstride_data.commission_delivery_claim_login(%s,%s::name,%s::name)",
                (original.pk, worker, legacy),
            )
            cursor.execute(
                "UPDATE hookstride_data.projects SET delivery_authority_handoff_epoch=%s,"
                "delivery_authority_allocation_id=%s,delivery_authority_grant_epoch=%s "
                "WHERE id=%s",
                (original.django_admission_epoch, old.pk, old.epoch, original.pk),
            )
            cursor.execute(
                "INSERT INTO hookstride_data.managed_inbound_authority(project_id,expires_at) "
                "VALUES(%s,clock_timestamp()+interval '5 minutes')",
                (original.pk,),
            )
        purchase = self.make_purchase()
        with patch(
            "apps.billing.event_plan_runtime.activation_runtime_ready",
            return_value=True,
        ):
            purchase = activate_paid_event_plan(
                workspace_id=original.account_id,
                purchase_id=purchase.pk,
                target_id=self.target,
            )
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT lot_id FROM hookstride_data.event_plan_meter_lots WHERE purchase_id=%s",
                (purchase.pk,),
            )
            lot = cursor.fetchone()[0]
        new = Project.objects.create(
            account_id=original.account_id,
            name="Actual new paid project",
            slug="actual-new-paid",
        )
        endpoint = Endpoint.objects.create(
            project=new, name="Receiver", url="https://example.com/new-paid"
        )
        _, raw = APIKey.issue(project=new, name="Actual new project write")
        with connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO hookstride_data.projects(id,active,monthly_limit,config_expires_at) "
                "VALUES(%s,false,0,TIMESTAMPTZ '1970-01-01 00:00:00+00')",
                (new.pk,),
            )
        # Direct preparation without a reciprocal configured target cannot
        # commit, including the otherwise irreversible source epoch.
        with (
            self.assertRaises(DatabaseError),
            transaction.atomic(),
            connection.cursor() as cursor,
        ):
            forced = uuid4()
            Project.objects.filter(pk=new.pk).update(django_admission_epoch=forced)
            cursor.execute(
                "SELECT hookstride_data.prepare_versioned_delivery_project(%s,%s,%s,%s,"
                "%s::name,%s::name,%s::name)",
                (
                    original.account_id,
                    new.pk,
                    self.target,
                    forced,
                    worker,
                    legacy,
                    publisher,
                ),
            )
            self.assertEqual(cursor.fetchone(), (True,))
            # Even an active shell with fresh generation cannot commit a
            # source/config stamp without exact scoped resource projection.
            cursor.execute("UPDATE hookstride_data.projects SET config_generation=1,"
                           "config_expires_at=clock_timestamp()+interval '5 minutes' WHERE id=%s",
                           (new.pk,))
        new.refresh_from_db()
        self.assertIsNone(new.django_admission_epoch)
        cfg = connection.settings_dict

        def dsn(login, password):
            return make_conninfo(
                host=cfg["HOST"],
                port=cfg["PORT"],
                dbname=cfg["NAME"],
                user=login,
                password=password,
                sslmode="disable",
            )

        before = WorkspaceGoAllocation.objects.count()
        with connect(dsn(cfg["USER"], cfg["PASSWORD"]), autocommit=True) as target:
            args = dict(
                workspace_id=original.account_id,
                expected_target_id=self.target,
                worker_login=worker,
                legacy_login=legacy,
                publisher_login=publisher,
                delivery_key=b"d" * 32,
                inbound_key=b"i" * 32,
            )
            with connection.cursor() as cursor:
                cursor.execute(f"GRANT UPDATE ON hookstride_data.delivery_outbox TO {publisher}")
            try:
                with self.assertRaises(DatabaseError):
                    commission_workspace(target, **args)
            finally:
                with connection.cursor() as cursor:
                    cursor.execute(
                        f"REVOKE UPDATE ON hookstride_data.delivery_outbox FROM {publisher}",
                    )
            self.assertEqual(commission_workspace(target, **args), "draining")
        new.refresh_from_db()
        self.assertIsNotNone(new.django_admission_epoch)
        self.assertEqual(WorkspaceGoAllocation.objects.count(), before)
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT active,delivery_authority_handoff_epoch,delivery_authority_allocation_id,"
                "delivery_authority_grant_epoch,versioned_delivery_target_id,"
                "versioned_billing_target_id "
                "FROM hookstride_data.projects WHERE id=%s",
                (new.pk,),
            )
            self.assertEqual(
                cursor.fetchone(),
                (True, new.django_admission_epoch, None, None, self.target, None),
            )
            for signature in (
                "versioned_billing_router_heartbeat(uuid,text)",
                "versioned_billing_route_key(bytea)",
                "versioned_billing_route_project(uuid)",
                "versioned_billing_route_source(uuid,uuid)",
            ):
                cursor.execute(
                    f"GRANT EXECUTE ON FUNCTION hookstride_data.{signature} "
                    "TO event_plan_router_fixture"
                )
            cursor.execute(
                "INSERT INTO hookstride_data.versioned_billing_router_runtime "
                "VALUES(true,'event_plan_router_fixture'::regrole::oid,%s,%s,"
                "clock_timestamp()+interval '1 hour',clock_timestamp()-interval '1 second')",
                (self.target, "b" * 64),
            )
            cursor.execute(
                "GRANT EXECUTE ON FUNCTION hookstride_data.event_plan_accept_outbound"
                "(bytea,text,text,text,jsonb,uuid,boolean) TO event_plan_outbound_fixture"
            )
            cursor.execute(
                "GRANT EXECUTE ON FUNCTION hookstride_data.versioned_billing_role_heartbeat"
                "(text,uuid,text) TO event_plan_outbound_fixture"
            )
            cursor.execute(
                "INSERT INTO hookstride_data.versioned_billing_role_commission"
                "(kind,login_oid,target_id,runtime_manifest_digest,commissioning_until) "
                "VALUES('outbound','event_plan_outbound_fixture'::regrole::oid,%s,%s,"
                "clock_timestamp()+interval '1 hour')",
                (self.target, "b" * 64),
            )
            cursor.execute(
                "INSERT INTO hookstride_data.event_plan_outbound_runtime "
                "VALUES(true,'event_plan_outbound_fixture'::regrole::oid,%s,%s,"
                "clock_timestamp()-interval '1 second')",
                (self.target, "b" * 64),
            )
        router_dsn = dsn("event_plan_router_fixture", "synthetic-new-project")
        outbound_dsn = dsn("event_plan_outbound_fixture", "synthetic-new-project")
        with (
            connect(router_dsn, autocommit=True) as router,
            connect(outbound_dsn, autocommit=True) as outbound,
        ):
            router.execute(
                "SELECT hookstride_data.versioned_billing_router_heartbeat(%s,%s)",
                (self.target, "b" * 64),
            )
            outbound.execute(
                "SELECT hookstride_data.versioned_billing_role_heartbeat('outbound',%s,%s)",
                (self.target, "b" * 64),
            )
        binary = os.environ["HOOKSTRIDE_VERSIONED_OUTBOUND_TEST_BINARY"]
        self.assertTrue(Path(binary).is_file())

        def run(mode):
            result = subprocess.run(
                [
                    binary,
                    "-test.run",
                    "^TestVersionedNewProjectCommissionHTTPS$",
                    "-test.v",
                ],
                env={
                    "PATH": os.defpath,
                    "RUNNER_ENVIRONMENT": "github-hosted",
                    "HOOKSTRIDE_NEW_PROJECT_ROUTER_DSN": router_dsn,
                    "HOOKSTRIDE_NEW_PROJECT_OUTBOUND_DSN": outbound_dsn,
                    "HOOKSTRIDE_NEW_PROJECT_TOKEN": raw,
                    "HOOKSTRIDE_NEW_PROJECT_DESTINATION": str(endpoint.pk),
                    "HOOKSTRIDE_NEW_PROJECT_MODE": mode,
                },
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stdout[-3000:])

        run("blocked")
        # The true saved source configuration changes after preparation;
        # a stale owner receipt must not stamp a new current billing roster.
        endpoint.name="Updated receiver before roster"
        endpoint.save(update_fields=["name","updated_at"])
        with self._scope_publisher() as scope:
            with self.assertRaises(Error):
                self._publish_scope(scope,lot)
            with connect(dsn(cfg["USER"],cfg["PASSWORD"]),autocommit=True) as target:
                self.assertEqual(commission_workspace(target,**args),"draining")
            with connection.cursor() as cursor:
                cursor.execute("SELECT lot_id FROM hookstride_data.event_plan_meter_lots "
                               "WHERE workspace_id=%s AND sealed_at IS NULL ORDER BY lot_id",
                               (original.account_id,))
                active_lots=[row[0] for row in cursor.fetchall()]
            self.assertIn(lot,active_lots)
            for current_lot in active_lots:
                self.assertIsNotNone(self._publish_scope(scope,current_lot))
        run("funded")
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT count(*),sum(units) FROM hookstride_data.event_plan_meter_receipts "
                "WHERE project_id=%s",
                (new.pk,),
            )
            self.assertEqual(cursor.fetchone(), (1, 1))
            cursor.execute(
                "SELECT count(*) FROM hookstride_data.monthly_usage WHERE project_id=%s",
                (new.pk,),
            )
            self.assertEqual(cursor.fetchone(), (0,))
        with connect(dsn(cfg["USER"], cfg["PASSWORD"]), autocommit=True) as target:
            self.assertEqual(commission_workspace(target, **args), "refreshed")
        self.assertEqual(
            Project.objects.get(pk=new.pk).django_admission_epoch,
            new.django_admission_epoch,
        )
        self.assertEqual(WorkspaceGoAllocation.objects.count(), before)
