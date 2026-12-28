"""Actual disposable source and target project commissioning, no live writes."""

import base64
import hashlib
import os
import subprocess
from datetime import UTC, timedelta
from pathlib import Path
from time import sleep
from unittest.mock import patch
from urllib.parse import quote, urlencode
from uuid import uuid4

from django.db import DatabaseError, connection, transaction
from django.test import override_settings
from django.utils import timezone
from psycopg import Error, connect
from psycopg.conninfo import make_conninfo

from apps.billing.event_plan_runtime import activate_paid_event_plan
from apps.billing.go_escrow import GoEscrowConflict
from apps.billing.models import EventPlanFreePeriod, WorkspaceGoAllocation
from apps.controlplane.go_fleet_commission import commission_workspace
from apps.controlplane.go_versioned_inbound_refresh import publish_versioned_workspace_inbound
from apps.controlplane.passwordless import verified_user
from apps.ingress.models import EventRoute, IncomingSource
from apps.webhooks.models import APIKey, Endpoint, Project, UsageMonthly
from tests.project_fixtures import create_test_project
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
            "versioned_inbound_scope_fixture",
            "versioned_inbound_base_fixture",
            "event_plan_inbound_fixture",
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
        self._exercise_inbound_source_publication(new,endpoint,args,dsn,binary)
        self._exercise_pristine_free_bootstrap(args,dsn,binary)
        self._exercise_legacy_free_calendar(args,dsn,binary,worker,legacy,publisher)


    def _exercise_inbound_source_publication(self, project, endpoint, args, dsn, binary):
        # Reuse the actual same-DB source and target configuration prepared
        # above, not a synthetic hand-inserted source projection.
        cfg=connection.settings_dict
        key=b"b"*32
        with override_settings(
            WEBHOOK_INGRESS_ENCRYPTION_KEY=base64.b64encode(key).decode(),
            WEBHOOK_INGRESS_ENABLED=True,
        ):
            source=IncomingSource.objects.create(
                project=project,name="Actual publisher source",provider="custom",
                go_managed=True,signing_secret="synthetic-versioned-custom-source-secret",
            )
            EventRoute.objects.create(source=source,endpoint=endpoint,event_pattern="fixture.fanout")
            reference_source=IncomingSource.objects.create(
                project=project,name="Actual reference source",provider="custom",
                go_managed=True,signing_secret="synthetic-versioned-custom-source-secret",
                routing="reference",reference_path="data.reference",
            )
            expanded_provider=IncomingSource.objects.create(
                project=project,name="Actual expanded provider source",provider="github",
                go_managed=True,signing_secret="synthetic-versioned-custom-source-secret",
            )
            EventRoute.objects.create(
                source=expanded_provider,endpoint=endpoint,event_pattern="github.event",
            )
            with connect(dsn(cfg["USER"],cfg["PASSWORD"]),autocommit=True) as target:
                self.assertIn(commission_workspace(target,**{**args,"inbound_key":key}),
                              {"refreshed","draining"})
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT lot_id FROM hookstride_data.event_plan_meter_lots "
                    "WHERE workspace_id=%s AND sealed_at IS NULL ORDER BY lot_id",
                    (project.account_id,),
                )
                lots=[row[0] for row in cursor.fetchall()]
            with self._scope_publisher(reuse=True) as scope:
                for lot in lots:
                    self.assertIsNotNone(self._publish_scope(scope,lot))
            with connection.cursor() as cursor:
                cursor.execute((ROOT/"dataplane/versioned_billing_connection_identity.sql").read_text())
                cursor.execute((ROOT/"dataplane/versioned_inbound_scope_publisher.sql").read_text())
                cursor.execute((ROOT/"dataplane/versioned_reference_owner.sql").read_text())
                cursor.execute(
                    """INSERT INTO hookstride_data.versioned_billing_connection_pin
                       (singleton,base_login_oid,target_id,runtime_manifest_digest,database_oid,
                        system_identifier_sha256,server_address,server_port,commissioning_until)
                       SELECT true,'versioned_inbound_base_fixture'::regrole::oid,%s,%s,d.oid,
                          encode(sha256(convert_to(c.system_identifier::text,'UTF8')),'hex'),
                          inet_server_addr(),inet_server_port(),clock_timestamp()+interval '1 hour'
                       FROM pg_database d CROSS JOIN pg_control_system() c
                       WHERE d.datname=current_database()""",(self.target,"b"*64),
                )
                for role,signatures in (
                    ("versioned_inbound_scope_fixture",(
                        "publish_versioned_inbound_source(uuid,text,uuid,uuid)",
                        "versioned_billing_connection_identity()",
                    )),
                    ("event_plan_inbound_fixture",(
                        "event_plan_inbound_snapshot(uuid,uuid)",
                        "event_plan_accept_inbound(uuid,uuid,uuid,bytea,text,text,text,text[])",
                        "versioned_billing_role_heartbeat(text,uuid,text)",
                        "versioned_billing_connection_identity()",
                    )),
                ):
                    for signature in signatures:
                        cursor.execute(f"GRANT EXECUTE ON FUNCTION hookstride_data.{signature} "
                                       f"TO {role}")
                cursor.execute(
                    """INSERT INTO hookstride_data.versioned_billing_role_commission
                       (kind,login_oid,target_id,runtime_manifest_digest,commissioning_until)
                       VALUES('inbound_scope','versioned_inbound_scope_fixture'::regrole::oid,%s,%s,
                              clock_timestamp()+interval '1 hour'),
                             ('inbound','event_plan_inbound_fixture'::regrole::oid,%s,%s,
                              clock_timestamp()+interval '1 hour')""",
                    (self.target,"b"*64,self.target,"b"*64),
                )
                cursor.execute(
                    """INSERT INTO hookstride_data.event_plan_inbound_runtime
                       VALUES(true,'event_plan_inbound_fixture'::regrole::oid,%s,%s,
                              clock_timestamp()-interval '1 second')""",(self.target,"b"*64),
                )
                cursor.execute("SELECT count(*) FROM "
                               "hookstride_data.event_plan_inbound_source_projection")
                self.assertEqual(cursor.fetchone(),(0,))
            ca=os.environ["HOOKSTRIDE_BILLING_ROUTER_TEST_CA"]
            self.assertTrue(Path(ca).is_file())
            def tls(login):
                query=urlencode({"sslmode":"verify-full","sslrootcert":ca})
                return (f"postgresql://{login}:synthetic-new-project@{cfg['HOST']}:{cfg['PORT']}/"
                        f"{quote(cfg['NAME'],safe='')}?{query}")
            with connect(tls("versioned_inbound_scope_fixture"),autocommit=True) as publisher:
                with connection.cursor() as cursor:
                    cursor.execute(
                        "SELECT trusted_reference_mode, "
                        "trusted_reference_published_epoch IS NOT NULL "
                        "FROM hookstride_data.inbound_source_configs WHERE id=%s",
                        (reference_source.pk,),
                    )
                    self.assertEqual(cursor.fetchone(),(True,True))
                self.assertTrue(publish_versioned_workspace_inbound(
                    publisher,project.account_id,self.target,"b"*64,
                ))
                self.assertEqual(publisher.execute(
                    "SELECT hookstride_data.publish_versioned_inbound_source(%s,%s,%s,%s)",
                    (self.target,"b"*64,uuid4(),source.pk),
                ).fetchone(),(False,))
                with self.assertRaises(Error):
                    publisher.execute("SELECT * FROM hookstride_data.inbound_source_configs")
                with connection.cursor() as cursor:
                    cursor.execute(
                        """SELECT x.project_id,x.workspace_id,x.target_id,x.source_revision,
                                  x.snapshot_sha256=sha256(c.config),x.expires_at>clock_timestamp()
                           FROM hookstride_data.event_plan_inbound_source_projection x
                           JOIN hookstride_data.inbound_source_configs c ON c.id=x.source_id
                           WHERE x.source_id=%s""",(source.pk,),
                    )
                    self.assertEqual(cursor.fetchone(),
                                     (project.pk,project.account_id,self.target,source.updated_at,True,True))
                with connect(tls("event_plan_inbound_fixture"),autocommit=True) as inbound:
                    inbound.execute(
                        "SELECT hookstride_data.versioned_billing_role_heartbeat('inbound',%s,%s)",
                        (self.target,"b"*64),
                    )
                result=subprocess.run(
                    [binary,"-test.run","^TestVersionedInboundRestrictedHTTPS$","-test.v"],
                    timeout=45,check=False,capture_output=True,text=True,
                    env={
                        "PATH":os.defpath,"RUNNER_ENVIRONMENT":"github-hosted",
                        "HOOKSTRIDE_VERSIONED_INBOUND_TEST_DSN":tls("event_plan_inbound_fixture"),
                        "HOOKSTRIDE_VERSIONED_INBOUND_MODE":"publisher-one",
                        "HOOKSTRIDE_VERSIONED_INBOUND_SOURCE":str(source.pk),
                        "HOOKSTRIDE_VERSIONED_INBOUND_FOREIGN_SOURCE":str(uuid4()),
                        "HOOKSTRIDE_VERSIONED_INBOUND_FOREIGN_DESTINATION":str(uuid4()),
                    },
                )
                self.assertEqual(result.returncode,0,result.stdout[-3000:])
                with connection.cursor() as cursor:
                    cursor.execute(
                        """SELECT policy,count(*),sum(units),min(payload_bytes),max(payload_bytes)
                           FROM hookstride_data.event_plan_meter_receipts
                           WHERE project_id=%s AND kind='inbound'
                           GROUP BY policy ORDER BY policy""",
                        (project.pk,),
                    )
                    self.assertEqual(cursor.fetchall(),[
                        ("event-v1",4,4,65537,65537),("payload-64kib-v1",1,2,65537,65537),
                    ])
                self._exercise_reference_registration(
                    project,endpoint,reference_source,tls("event_plan_inbound_fixture"),
                )
                source.name="Current source changed"
                source.save(update_fields=["name","updated_at"])
                self.assertFalse(publish_versioned_workspace_inbound(
                    publisher,project.account_id,self.target,"b"*64,
                ))


    def _exercise_reference_registration(self, project, endpoint, source, inbound_dsn):
        from rest_framework.test import APIClient

        from apps.ingress.models import ReferenceBinding, ReferenceRegistrationKey
        from apps.ingress.reference_store import (
            publish_reference_binding,
            reference_target,
            retire_reference_binding,
        )

        self.assertEqual(reference_target(project=project),(None,self.target))
        key,raw=ReferenceRegistrationKey.issue(
            source=source,endpoint=endpoint,name="Actual same-DB register only",
            expires_at=timezone.now()+timedelta(days=1),
        )
        client=APIClient()
        url="/control/v2/incoming/register-reference/"
        response=client.post(url,{"reference":"actual-buyer"},format="json",secure=True,
                             HTTP_AUTHORIZATION=f"Bearer {raw}")
        self.assertEqual(response.status_code,201,response.data)
        binding=ReferenceBinding.objects.get(pk=response.data["id"])
        repeat=client.post(url,{"reference":"actual-buyer"},format="json",secure=True,
                           HTTP_AUTHORIZATION=f"Bearer {raw}")
        self.assertEqual(repeat.status_code,200,repeat.data)
        self.assertEqual(repeat.data["id"],str(binding.pk))
        scope={
            "workspace":project.account_id,"project":project.pk,"source":source.pk,
            "destination":endpoint.pk,"binding":binding.pk,"reference":binding.reference,
        }
        with connection.cursor() as cursor:
            cursor.execute(
                """SELECT binding_id,destination_id FROM hookstride_data.inbound_reference_bindings
                    WHERE source_id=%s AND reference=%s""",(source.pk,binding.reference),
            )
            self.assertEqual(cursor.fetchone(),(binding.pk,endpoint.pk))
        self.assertFalse(publish_reference_binding(**{**scope,"binding":uuid4()}))
        self.assertFalse(retire_reference_binding(**{**scope,"destination":uuid4()}))
        with connect(inbound_dsn,autocommit=True) as inbound:
            with self.assertRaises(Error) as unauthorized:
                inbound.execute(
                    "SELECT hookstride_data.versioned_reference_owner_write("
                    "'retire',%s,%s,%s,%s,%s,%s,%s)",
                    (self.target,project.account_id,project.pk,source.pk,endpoint.pk,
                     binding.pk,binding.reference),
                )
            self.assertEqual(unauthorized.exception.sqlstate,"42501")
        # Real source deletion and target retirement are one transaction.
        with self.assertRaises(RuntimeError), transaction.atomic():
            self.assertTrue(retire_reference_binding(**scope))
            binding.delete()
            raise RuntimeError("synthetic source rollback")
        binding=ReferenceBinding.objects.get(pk=scope["binding"])
        with connection.cursor() as cursor:
            cursor.execute("SELECT count(*) FROM hookstride_data.inbound_reference_tombstones"
                           " WHERE binding_id=%s",(binding.pk,))
            self.assertEqual(cursor.fetchone(),(0,))
            cursor.execute("SELECT count(*) FROM hookstride_data.inbound_reference_bindings"
                           " WHERE binding_id=%s",(binding.pk,))
            self.assertEqual(cursor.fetchone(),(1,))
        with transaction.atomic():
            self.assertTrue(retire_reference_binding(**scope))
            binding.delete()
        with connection.cursor() as cursor:
            cursor.execute("SELECT count(*) FROM hookstride_data.inbound_reference_bindings"
                           " WHERE binding_id=%s",(scope["binding"],))
            self.assertEqual(cursor.fetchone(),(0,))
            cursor.execute("SELECT count(*) FROM hookstride_data.inbound_reference_tombstones"
                           " WHERE binding_id=%s",(scope["binding"],))
            self.assertEqual(cursor.fetchone(),(1,))
        self.assertFalse(publish_reference_binding(**scope))
        key.is_active=False
        key.save(update_fields=["is_active"])
        revoked=client.post(url,{"reference":"wrong-after-revoke"},format="json",secure=True,
                            HTTP_AUTHORIZATION=f"Bearer {raw}")
        self.assertEqual(revoked.status_code,401)

    def _exercise_pristine_free_bootstrap(self, args, dsn, binary):
        cfg=connection.settings_dict
        owner=verified_user(
            email=f"pristine-free-{uuid4()}@example.invalid",
            workspace_name="Pristine versioned Free",
        )
        project=create_test_project(owner)
        workspace=project.account_id
        endpoint=Endpoint.objects.create(
            project=project,name="Pristine receiver",url="https://example.com/new-free",
        )
        _,raw=APIKey.issue(project=project,name="Pristine versioned key")
        with connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO hookstride_data.projects(id,active,monthly_limit,config_expires_at) "
                "VALUES(%s,false,0,TIMESTAMPTZ '1970-01-01 00:00:00+00')",(project.pk,),
            )
        bootstrap={**args,"workspace_id":workspace}
        gate="apps.billing.event_plan_free.free_period_runtime_ready"
        with connect(dsn(cfg["USER"],cfg["PASSWORD"]),autocommit=True) as target:
            self.assertEqual(commission_workspace(target,**bootstrap),"draining")
            with (
                patch(gate,return_value=True),
                patch("apps.billing.event_plan_free._activate_free_period_locked",
                      side_effect=GoEscrowConflict("synthetic activation failure")),
                self.assertRaises(GoEscrowConflict),
            ):
                commission_workspace(target,**bootstrap)
            project.refresh_from_db()
            self.assertIsNone(project.django_admission_epoch)
            self.assertFalse(EventPlanFreePeriod.objects.filter(workspace_id=workspace).exists())
            self.assertFalse(WorkspaceGoAllocation.objects.filter(workspace_id=workspace).exists())
            with connection.cursor() as cursor:
                cursor.execute(
                    """SELECT active,versioned_delivery_target_id,versioned_billing_target_id
                       FROM hookstride_data.projects WHERE id=%s""",(project.pk,),
                )
                self.assertEqual(cursor.fetchone(),(False,None,None))
            with patch(gate,return_value=True):
                self.assertEqual(commission_workspace(target,**bootstrap),"activated")
        project.refresh_from_db()
        self.assertIsNotNone(project.django_admission_epoch)
        self.assertFalse(WorkspaceGoAllocation.objects.filter(workspace_id=workspace).exists())
        period=EventPlanFreePeriod.objects.get(workspace_id=workspace)
        with connection.cursor() as cursor:
            cursor.execute(
                """SELECT p.versioned_delivery_target_id,p.versioned_billing_target_id,
                          l.allocated,l.consumed,l.policy
                   FROM hookstride_data.projects p
                   JOIN hookstride_data.event_plan_meter_current_projects roster
                     ON roster.project_id=p.id
                   JOIN hookstride_data.event_plan_meter_lots l ON l.lot_id=roster.lot_id
                   WHERE p.id=%s AND l.free_period_id=%s""",(project.pk,period.pk),
            )
            self.assertEqual(cursor.fetchone(),(self.target,self.target,50000,0,"payload-64kib-v1"))
            cursor.execute(
                "GRANT EXECUTE ON FUNCTION hookstride_data.versioned_billing_connection_identity() "
                "TO event_plan_router_fixture,event_plan_outbound_fixture",
            )
        ca=os.environ["HOOKSTRIDE_BILLING_ROUTER_TEST_CA"]
        def tls(login):
            query=urlencode({"sslmode":"verify-full","sslrootcert":ca})
            return (f"postgresql://{login}:synthetic-new-project@{cfg['HOST']}:{cfg['PORT']}/"
                    f"{quote(cfg['NAME'],safe='')}?{query}")
        with (
            connect(tls("event_plan_router_fixture"),autocommit=True) as router,
            connect(tls("event_plan_outbound_fixture"),autocommit=True) as outbound,
        ):
            router.execute("SELECT hookstride_data.versioned_billing_router_heartbeat(%s,%s)",
                           (self.target,"b"*64))
            outbound.execute(
                "SELECT hookstride_data.versioned_billing_role_heartbeat('outbound',%s,%s)",
                (self.target,"b"*64),
            )
        result=subprocess.run(
            [binary,"-test.run","^TestVersionedNewProjectCommissionHTTPS$","-test.v"],
            timeout=30,check=False,capture_output=True,text=True,
            env={
                "PATH":os.defpath,"RUNNER_ENVIRONMENT":"github-hosted",
                "HOOKSTRIDE_NEW_PROJECT_ROUTER_DSN":tls("event_plan_router_fixture"),
                "HOOKSTRIDE_NEW_PROJECT_OUTBOUND_DSN":tls("event_plan_outbound_fixture"),
                "HOOKSTRIDE_NEW_PROJECT_TOKEN":raw,
                "HOOKSTRIDE_NEW_PROJECT_DESTINATION":str(endpoint.pk),
                "HOOKSTRIDE_NEW_PROJECT_MODE":"funded",
            },
        )
        self.assertEqual(result.returncode,0,result.stdout[-3000:])
        with connection.cursor() as cursor:
            cursor.execute(
                """SELECT allocated,consumed FROM hookstride_data.event_plan_meter_lots
                   WHERE free_period_id=%s""",(period.pk,),
            )
            self.assertEqual(cursor.fetchone(),(50000,1))

    def _exercise_legacy_free_calendar(self,args,dsn,binary,worker,legacy,publisher):
        cfg=connection.settings_dict
        owner=verified_user(
            email=f"legacy-calendar-free-{uuid4()}@example.invalid",
            workspace_name="Legacy Free calendar",
        )
        project=create_test_project(owner)
        workspace=project.account_id
        endpoint=Endpoint.objects.create(
            project=project,name="Legacy calendar receiver",url="https://example.com/free-calendar",
        )
        _,raw=APIKey.issue(project=project,name="Original calendar key")
        project.django_admission_epoch=uuid4()
        project.save(update_fields=["django_admission_epoch"])
        handoff=project.django_admission_epoch
        current=timezone.now().astimezone(UTC).date().replace(day=1)
        previous=(current-timedelta(days=1)).replace(day=1)
        old=WorkspaceGoAllocation.objects.create(
            workspace_id=workspace,target_id=self.target,source=WorkspaceGoAllocation.Source.FREE,
            epoch=1,month=previous,expires_at=timezone.now()+timedelta(seconds=8),
            units=50000,project_ids=[str(project.pk)],
        )
        with connection.cursor() as cursor:
            cursor.execute(
                """INSERT INTO hookstride_data.projects(id,active,monthly_limit,config_expires_at,
                   delivery_publisher_login) VALUES(%s,true,NULL,
                   clock_timestamp()+interval '5 minutes',%s::regrole::oid)""",
                (project.pk,publisher),
            )
            cursor.execute("INSERT INTO hookstride_data.workspace_intake_projects"
                           "(workspace_id,project_id) VALUES(%s,%s)",(workspace,project.pk))
            cursor.execute(
                "SELECT hookstride_data.commission_delivery_claim_login(%s,%s::name,%s::name)",
                (project.pk,worker,legacy),
            )
            cursor.execute(
                "UPDATE hookstride_data.projects SET delivery_authority_handoff_epoch=%s,"
                "delivery_authority_allocation_id=%s,delivery_authority_grant_epoch=%s "
                    "WHERE id=%s",
                (handoff,old.pk,old.epoch,project.pk),
            )
            cursor.execute(
                "INSERT INTO hookstride_data.managed_inbound_authority(project_id,expires_at) "
                "VALUES(%s,clock_timestamp()+interval '5 minutes')",(project.pk,),
            )
            cursor.execute(
                """INSERT INTO hookstride_data.workspace_intake_grants
                   (workspace_id,month,allocated,expires_at,allocation_id,allocation_epoch)
                   VALUES(%s,%s,%s,%s,%s,%s)""",
                (workspace,previous,old.units,old.expires_at,old.pk,old.epoch),
            )
            cursor.execute(
                "INSERT INTO hookstride_data.workspace_intake_grant_projects"
                "(allocation_id,project_id) VALUES(%s,%s)",(old.pk,project.pk),
            )
            cursor.execute(
                "INSERT INTO hookstride_data.monthly_usage(project_id,month,accepted) "
                "VALUES(%s,%s,3)",(project.pk,previous),
            )
        # The actual legacy intake trigger must fund the historical fixture
        # before the old grant expires. Wait for its real short database lease;
        # no trigger disable, fake accepted total, or clock substitution.
        with connection.cursor() as cursor:
            cursor.execute("SELECT %s-clock_timestamp()", (old.expires_at,))
            seconds=cursor.fetchone()[0].total_seconds()
        sleep(max(0,seconds)+0.1)
        subscription=project.subscription
        old_code,old_status,old_metadata=subscription.plan_code,subscription.status,subscription.metadata
        subscription.plan_code="flex"
        subscription.status="active"
        subscription.metadata={"flex_credits":0}
        subscription.save(update_fields=["plan_code","status","metadata"])
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT hookstride_data.versioned_legacy_free_calendar_workspace(%s,%s)",
                (workspace,self.target),
            )
            self.assertEqual(cursor.fetchone(),(False,))
        subscription.plan_code,subscription.status,subscription.metadata=(
            old_code,old_status,old_metadata,
        )
        subscription.save(update_fields=["plan_code","status","metadata"])
        bootstrap={**args,"workspace_id":workspace}
        gate="apps.billing.event_plan_free.free_period_runtime_ready"
        with connect(dsn(cfg["USER"],cfg["PASSWORD"]),autocommit=True) as target:
            self.assertEqual(commission_workspace(target,**bootstrap),"draining")
            old.refresh_from_db()
            self.assertIsNone(old.consumed)
            with connection.cursor() as cursor:
                cursor.execute("SELECT sealed_at FROM hookstride_data.workspace_intake_grants "
                               "WHERE allocation_id=%s",(old.pk,))
                self.assertEqual(cursor.fetchone(),(None,))
            with (
                patch(gate,return_value=True),
                patch("apps.billing.event_plan_free._activate_free_period_locked",
                      side_effect=GoEscrowConflict("synthetic calendar failure")),
                self.assertRaises(GoEscrowConflict),
            ):
                commission_workspace(target,**bootstrap)
            old.refresh_from_db()
            self.assertEqual(old.consumed,3)
            self.assertEqual(old.project_usage,{str(project.pk):3})
            self.assertEqual(UsageMonthly.objects.get(
                project=project,period_start=previous,
            ).go_events_ingested,3)
            self.assertFalse(EventPlanFreePeriod.objects.filter(workspace_id=workspace).exists())
            with connection.cursor() as cursor:
                cursor.execute(
                    """SELECT active,versioned_delivery_target_id,versioned_billing_target_id,
                              delivery_authority_handoff_epoch
                       FROM hookstride_data.projects WHERE id=%s""",(project.pk,),
                )
                self.assertEqual(cursor.fetchone(),(True,None,None,handoff))
            with patch(gate,return_value=True):
                self.assertEqual(commission_workspace(target,**bootstrap),"activated")
        self.assertEqual(WorkspaceGoAllocation.objects.filter(workspace_id=workspace).count(),1)
        period=EventPlanFreePeriod.objects.get(workspace_id=workspace)
        self.assertEqual((period.calendar_month,period.units,period.payload_policy),
                         (current,50000,"payload-64kib-v1"))
        with connection.cursor() as cursor:
            cursor.execute(
                """SELECT p.versioned_delivery_target_id,p.versioned_billing_target_id,
                          p.delivery_authority_handoff_epoch,l.allocated,l.consumed
                   FROM hookstride_data.projects p
                   JOIN hookstride_data.event_plan_meter_current_projects roster
                     ON roster.project_id=p.id
                   JOIN hookstride_data.event_plan_meter_lots l ON l.lot_id=roster.lot_id
                   WHERE p.id=%s AND l.free_period_id=%s""",(project.pk,period.pk),
            )
            self.assertEqual(cursor.fetchone(),(self.target,self.target,handoff,50000,0))
        ca=os.environ["HOOKSTRIDE_BILLING_ROUTER_TEST_CA"]
        def tls(login):
            query=urlencode({"sslmode":"verify-full","sslrootcert":ca})
            return (f"postgresql://{login}:synthetic-new-project@{cfg['HOST']}:{cfg['PORT']}/"
                    f"{quote(cfg['NAME'],safe='')}?{query}")
        with (
            connect(tls("event_plan_router_fixture"),autocommit=True) as router,
            connect(tls("event_plan_outbound_fixture"),autocommit=True) as outbound,
        ):
            router.execute("SELECT hookstride_data.versioned_billing_router_heartbeat(%s,%s)",
                           (self.target,"b"*64))
            outbound.execute(
                "SELECT hookstride_data.versioned_billing_role_heartbeat('outbound',%s,%s)",
                (self.target,"b"*64),
            )
        result=subprocess.run(
            [binary,"-test.run","^TestVersionedNewProjectCommissionHTTPS$","-test.v"],
            timeout=30,check=False,capture_output=True,text=True,
            env={
                "PATH":os.defpath,"RUNNER_ENVIRONMENT":"github-hosted",
                "HOOKSTRIDE_NEW_PROJECT_ROUTER_DSN":tls("event_plan_router_fixture"),
                "HOOKSTRIDE_NEW_PROJECT_OUTBOUND_DSN":tls("event_plan_outbound_fixture"),
                "HOOKSTRIDE_NEW_PROJECT_TOKEN":raw,
                "HOOKSTRIDE_NEW_PROJECT_DESTINATION":str(endpoint.pk),
                "HOOKSTRIDE_NEW_PROJECT_MODE":"funded",
            },
        )
        self.assertEqual(result.returncode,0,result.stdout[-3000:])
        with connection.cursor() as cursor:
            cursor.execute("SELECT consumed FROM hookstride_data.event_plan_meter_lots "
                           "WHERE free_period_id=%s",(period.pk,))
            self.assertEqual(cursor.fetchone(),(1,))
        old.refresh_from_db()
        self.assertEqual(old.consumed,3)


    def _exercise_versioned_private_control_source(self,project,workspace,router_login,tls):
        from apps.controlplane.models import (
            AccountMembership,
            ControlToken,
            UserMFA,
            UserPublicIdentity,
        )
        from apps.security.models import (
            WorkspaceSAMLBinding,
            WorkspaceSAMLConfiguration,
            WorkspaceSAMLSession,
        )
        from apps.security.saml_entitlement import workspace_saml_authority

        project.refresh_from_db()
        actor,_=UserPublicIdentity.objects.get_or_create(user=self.owner)
        member=AccountMembership.objects.get(account_id=workspace,user=self.owner,is_active=True)
        token,raw_session=ControlToken.issue(
            user=self.owner,name="Dashboard session",expires_at=timezone.now()+timedelta(hours=1),
            mfa_verified=True,login_method="email_code",
        )
        self.assertTrue(UserMFA.objects.filter(user=self.owner,confirmed_at__isnull=False).exists())
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT config_generation FROM hookstride_data.projects WHERE id=%s",
                (project.pk,),
            )
            generation=cursor.fetchone()[0]
        def arguments(**changes):
            values={
                "actor_id":actor.public_id,"token_id":token.pk,"membership_id":member.pk,
                "workspace":workspace,"project":project.pk,"handoff":project.django_admission_epoch,
                "generation":generation,"role":member.role,"action":"studio",
                "expires":int(timezone.now().timestamp())+15,"deferred":False,
            }
            values.update(changes)
            return tuple(values.values())
        statement=("SELECT hookstride_data.versioned_private_control_scope("
                   "%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)")
        def accepted(**changes):
            with connection.cursor() as cursor:
                cursor.execute(statement,arguments(**changes))
                self.assertEqual(cursor.fetchone(),(generation,))
        def denied(**changes):
            with (
                self.assertRaises(DatabaseError),transaction.atomic(),connection.cursor() as cursor,
            ):
                cursor.execute(statement,arguments(**changes))

        accepted()
        accepted(action="studio_capability",generation=0)
        accepted(action="replay")
        accepted(action="bulk_replay")
        from rest_framework.request import Request
        from rest_framework.test import APIRequestFactory

        from apps.events.versioned_control_command import DOMAIN, prepare_command, signer

        request=Request(APIRequestFactory().post(
            "/private-fixture/",HTTP_AUTHORIZATION="Bearer "+raw_session,
        ))
        request.user=self.owner
        request.auth=token
        endpoint=Endpoint.objects.filter(project=project,is_active=True,transport="http").first()
        with override_settings(SECRET_KEY="synthetic-control-signing-root-"+"x"*64):
            body,key_id,signature=prepare_command(
                request,project.pk,action="quick",request_id=uuid4(),destination_id=endpoint.pk,
            )
            self.assertFalse(connection.in_atomic_block)
            expected_key,private=signer()
            self.assertEqual(key_id,expected_key)
            private.public_key().verify(base64.urlsafe_b64decode(signature+"=="),DOMAIN+body)
            import json

            signed=json.loads(body)
            self.assertEqual(
                (signed["actor"],signed["session"],signed["membership"],signed["target"],
                 signed["manifest"],signed["generation"],signed["destination"]),
                (str(actor.public_id),str(token.pk),str(member.pk),str(self.target),"b"*64,
                 generation,str(endpoint.pk)),
            )
            self.assertNotIn(raw_session.encode(),body)
            result=subprocess.run(
                [os.environ["HOOKSTRIDE_VERSIONED_OUTBOUND_TEST_BINARY"],
                 "-test.run","^TestVersionedControlCommandPythonEnvelope$","-test.v"],
                timeout=10,check=False,capture_output=True,text=True,
                env={
                    "PATH":os.defpath,"RUNNER_ENVIRONMENT":"github-hosted",
                    "HOOKSTRIDE_PRIVATE_CONTROL_SYNTHETIC_BODY":base64.b64encode(body).decode(),
                    "HOOKSTRIDE_PRIVATE_CONTROL_SYNTHETIC_PUBLIC":base64.b64encode(
                        private.public_key().public_bytes_raw(),
                    ).decode(),
                    "HOOKSTRIDE_PRIVATE_CONTROL_SYNTHETIC_KEYID":key_id,
                    "HOOKSTRIDE_PRIVATE_CONTROL_SYNTHETIC_SIGNATURE":signature,
                },
            )
            self.assertEqual(result.returncode,0,result.stdout[-3000:])
            self.assertIn("--- PASS: TestVersionedControlCommandPythonEnvelope",result.stdout)
            from rest_framework.exceptions import PermissionDenied

            with transaction.atomic(),self.assertRaises(PermissionDenied):
                prepare_command(
                    request,project.pk,action="quick",request_id=uuid4(),destination_id=endpoint.pk,
                )
        for changes in (
            {"actor_id":uuid4()},{"token_id":uuid4()},{"membership_id":uuid4()},
            {"workspace":uuid4()},{"project":uuid4()},{"handoff":uuid4()},
            {"generation":generation+1},{"role":"viewer"},{"deferred":True},
            {"expires":int(timezone.now().timestamp())-1},{"action":"unknown"},
        ):
            with self.subTest(private_scope=tuple(changes)):
                denied(**changes)
        with transaction.atomic():
            ControlToken.objects.filter(pk=token.pk).update(is_active=False)
            denied()
            transaction.set_rollback(True)
        with transaction.atomic():
            AccountMembership.objects.filter(pk=member.pk).update(role="viewer")
            denied()
            transaction.set_rollback(True)
        with transaction.atomic():
            UserMFA.objects.filter(user=self.owner).update(confirmed_at=None)
            denied()
            transaction.set_rollback(True)
        with connect(tls(router_login),autocommit=True) as wrong_role,self.assertRaises(Error):
            wrong_role.execute(statement,arguments())
        # A real exact Team-bound source session must retain the same
        # versioned paid purchase, membership and configuration revision.
        authority=workspace_saml_authority(workspace)
        self.assertIsNotNone(authority)
        configuration=WorkspaceSAMLConfiguration.objects.create(
            account_id=workspace,certificate_expires_at=timezone.now()+timedelta(hours=1),
            **authority.binding(),
        )
        binding=WorkspaceSAMLBinding.objects.create(
            membership=member,configuration=configuration,
            configuration_revision=configuration.revision,trust_updated_at=configuration.updated_at,
            membership_updated_at=member.updated_at,subject_digest="a"*64,
        )
        saml,_=ControlToken.issue(
            user=self.owner,name="Dashboard session",expires_at=timezone.now()+timedelta(hours=1),
            mfa_verified=True,login_method="saml",
        )
        WorkspaceSAMLSession.objects.create(
            token=saml,binding=binding,configuration_revision=configuration.revision,
        )
        accepted(token_id=saml.pk)
        with transaction.atomic():
            WorkspaceSAMLConfiguration.objects.filter(pk=configuration.pk).update(revision=uuid4())
            denied(token_id=saml.pk)
            transaction.set_rollback(True)
        with transaction.atomic():
            WorkspaceSAMLConfiguration.objects.filter(pk=configuration.pk).update(
                versioned_team_activation_digest="f"*64,
            )
            denied(token_id=saml.pk)
            transaction.set_rollback(True)

    def test_actual_active_legacy_free_paid_configuration_atomic(self):
        from apps.billing.operational_readiness import operational_evidence
        from apps.controlplane.go_versioned_project_commission import (
            _prepare_versioned_workspace_configuration_locked,
        )

        worker,legacy,publisher=(
            "versioned_fleet_worker","versioned_fleet_legacy","versioned_fleet_publisher",
        )
        router_login="event_plan_router_fixture"
        outbound_login="event_plan_outbound_fixture"
        base_login="versioned_inbound_base_fixture"
        scope_login="versioned_inbound_scope_fixture"
        inbound_login="event_plan_inbound_fixture"
        poll_runtime="versioned_polling_runtime_fixture"
        poll_publisher="versioned_polling_publisher_fixture"
        poll_control="versioned_polling_control_fixture"
        mtls_publisher="versioned_mtls_publisher_fixture"
        mtls_inbound="versioned_mtls_client_publisher_fixture"
        private_listener,private_writer=("versioned_private_listener_fixture","versioned_private_writer_fixture")
        roles=(worker,legacy,publisher,router_login,outbound_login,base_login,scope_login,
               inbound_login,poll_runtime,poll_publisher,poll_control,mtls_publisher,mtls_inbound,
               private_listener,private_writer)
        with connection.cursor() as cursor:
            for filename in (
                "paid_pending_publisher_draft.sql","delivery_claim_authority_draft.sql",
                "delivery_retention_authority.sql","custom_period_foundation.sql","custom_scope_roster.sql",
                "versioned_outbound_acceptance_witness.sql",
                "polling_control_authority.sql","polling_runtime_authority.sql",
                "polling_role_readiness.sql","polling_lease_schema.sql","polling_leases.sql",
                "polling_projection.sql","event_plan_polling.sql","event_plan_holds.sql",
                "custom_period_meter.sql","event_plan_outbound_acceptance.sql","event_plan_funded_retention.sql",
                "event_plan_inbound_acceptance.sql","custom_inbound_meter.sql","event_plan_inbound_holds.sql",
                "custom_held_meter.sql","custom_financial_reconciliation.sql",
                "custom_scope_publisher.sql","custom_delivery_authority.sql",
                "versioned_billing_router.sql","versioned_billing_role_heartbeat.sql",
                "versioned_billing_connection_identity.sql","versioned_delivery_project_commission.sql",
                "experimental/scheduled_replay_reservation.sql",
                "experimental/scheduled_replay_publication.sql",
                "experimental/scheduled_replay_due.sql",
                "experimental/lease_replay_recovery.sql",
                "experimental/lease_replay_publication.sql",
                "versioned_auto_replay_authority.sql",
                "versioned_polling_publication.sql","versioned_polling_group_scope.sql",
                "versioned_inbound_scope_publisher.sql",
                "inbound_mtls_bound.sql","inbound_mtls_publish.sql","delivery_mtls_authority.sql",
                "versioned_mtls_delivery_publication.sql","versioned_mtls_funded_continuity.sql",
                "versioned_mtls_client_ingress.sql","versioned_mtls_client_readiness.sql",
                "versioned_billing_operational_readiness.sql","versioned_billing_operational_status.sql",
                "versioned_paid_activation_configuration.sql",
                "versioned_paid_configuration_witness.sql","versioned_paid_inbound_projection.sql",
                "versioned_paid_polling_projection.sql","versioned_paid_mtls_projection.sql",
                "versioned_paid_replay_projection.sql","versioned_private_control_source.sql",
                "versioned_private_control_proof.sql",
                "versioned_private_control_wire_readiness.sql",
            ):
                cursor.execute((ROOT/"dataplane"/filename).read_text())
            cursor.execute(
                "ALTER TABLE hookstride_data.destinations "
                "DROP CONSTRAINT go_destination_http_transport_only, "
                "ADD CONSTRAINT go_destination_transport_valid "
                "CHECK(transport IN('http','polling'))"
            )
            for login in roles:
                cursor.execute(
                    f"CREATE ROLE {login} LOGIN NOINHERIT PASSWORD 'synthetic-new-project'",
                )
                cursor.execute(f"GRANT USAGE ON SCHEMA hookstride_data TO {login}")
            cursor.execute(
                "GRANT EXECUTE ON FUNCTION hookstride_data.prune_commissioned_history(uuid) "
                f"TO {worker}",
            )
            cursor.execute("INSERT INTO hookstride_data.compatible_delivery_logins "
                           "VALUES(%s::regrole::oid)",(worker,))
            cursor.execute(
                """INSERT INTO hookstride_data.versioned_billing_connection_pin
                   (singleton,base_login_oid,target_id,runtime_manifest_digest,database_oid,
                    system_identifier_sha256,server_address,server_port,commissioning_until)
                   SELECT true,%s::regrole::oid,%s,%s,d.oid,
                    encode(sha256(convert_to(c.system_identifier::text,'UTF8')),'hex'),
                    inet_server_addr(),inet_server_port(),clock_timestamp()+interval '1 hour'
                   FROM pg_database d CROSS JOIN pg_control_system() c
                   WHERE d.datname=current_database()""",(base_login,self.target,"b"*64),
            )
            for login in (base_login,router_login,outbound_login,scope_login,inbound_login,
                          poll_runtime,poll_publisher,poll_control,mtls_publisher,mtls_inbound,
                          worker,publisher,private_listener,private_writer):
                cursor.execute(
                    "GRANT EXECUTE ON FUNCTION hookstride_data."
                    f"versioned_billing_connection_identity() TO {login}",
                )
            for signature in (
                "versioned_billing_router_heartbeat(uuid,text)","versioned_billing_route_key(bytea)",
                "versioned_billing_route_project(uuid)","versioned_billing_route_source(uuid,uuid)",
            ):
                cursor.execute(f"GRANT EXECUTE ON FUNCTION hookstride_data.{signature} "
                               f"TO {router_login}")
            cursor.execute(
                """INSERT INTO hookstride_data.versioned_billing_router_runtime
                   VALUES(true,%s::regrole::oid,%s,%s,clock_timestamp()+interval '1 hour',
                          clock_timestamp()-interval '1 second')""",
                (router_login,self.target,"b"*64),
            )
            for signature in (
                "versioned_billing_role_heartbeat(text,uuid,text)",
                "event_plan_accept_outbound(bytea,text,text,text,jsonb,uuid,boolean)",
            ):
                cursor.execute(f"GRANT EXECUTE ON FUNCTION hookstride_data.{signature} "
                               f"TO {outbound_login}")
            cursor.execute(
                """INSERT INTO hookstride_data.versioned_billing_role_commission
                   VALUES('outbound',%s::regrole::oid,%s,%s,clock_timestamp()+interval '1 hour')""",
                (outbound_login,self.target,"b"*64),
            )
            cursor.execute(
                """INSERT INTO hookstride_data.event_plan_outbound_runtime
                   VALUES(true,%s::regrole::oid,%s,%s,clock_timestamp()-interval '1 second')""",
                (outbound_login,self.target,"b"*64),
            )
            for login,signatures in (
                (private_listener,("versioned_private_control_role_state(text)",
                                   "versioned_private_control_read_verifier()",
                                   "versioned_private_control_capability(jsonb,text)",
                                   "versioned_private_control_observe(jsonb,bytea,text,uuid)",
                                   "versioned_private_control_wire_observe(uuid,uuid,text,text,bigint,bigint)")),
                (private_writer,("versioned_private_control_role_state(text)",
                                 "versioned_private_control_accept(bytea,text,jsonb,uuid)",
                                 "versioned_private_control_wire_record(bytea)")),
                (worker,("refresh_versioned_replay_worker()",
                         "reserve_scheduled_replay(uuid,uuid)",
                         "advance_lease_replay(uuid,uuid,integer)",
                         "due_scheduled_replay_destinations(uuid,integer)",
                         "staging_replay_dispatch_allowed(uuid,uuid)",
                         "custom_dispatch_authorize(uuid,uuid,uuid,uuid)")),
                (publisher,("publish_scheduled_replay(uuid,bigint,jsonb)",
                            "publish_recovery_replay(uuid,bigint,jsonb)")),
                (scope_login,("publish_versioned_inbound_source(uuid,text,uuid,uuid)",)),
                (mtls_publisher,("publish_versioned_mtls_delivery(uuid,text,uuid,bigint)",)),
                (mtls_inbound,("publish_versioned_mtls_inbound(uuid,text,uuid,bigint)",
                               "versioned_mtls_inbound_role_state(text)")),
                (inbound_login,(
                    "event_plan_inbound_snapshot(uuid,uuid)",
                    "event_plan_accept_inbound(uuid,uuid,uuid,bytea,text,text,text,text[])",
                    "versioned_billing_role_heartbeat(text,uuid,text)",
                )),
                (poll_runtime,(
                    "polling_lease_runtime_ready(uuid)",
                    "poll_runtime_lease_batch(bytea,uuid,uuid,uuid,integer,integer)",
                    "poll_runtime_lease_ack(bytea,uuid,uuid,uuid,uuid,bigint)",
                )),
                (poll_publisher,("publish_versioned_polling_projection(uuid,text,uuid,bigint)",)),
                (poll_control,(
                    "polling_control_ready(uuid)",
                    "polling_project_capability(uuid,uuid,uuid,uuid)",
                    "polling_control_inventory(uuid,uuid)",
                    "polling_control_create_group(uuid,uuid,text,integer)",
                    "polling_control_delete_group(uuid,uuid,uuid,text)",
                    "polling_control_list_credentials(uuid,uuid,uuid,uuid,integer)",
                    "polling_control_issue(uuid,uuid,uuid,bytea,text,boolean,boolean,timestamptz)",
                    "polling_control_rotate(uuid,uuid,uuid,uuid,bytea,text,timestamptz)",
                    "polling_control_revoke(uuid,uuid,uuid,uuid)",
                )),
            ):
                for signature in signatures:
                    cursor.execute(
                        f"GRANT EXECUTE ON FUNCTION hookstride_data.{signature} TO {login}",
                    )
            for kind,login in (("inbound_scope",scope_login),("inbound",inbound_login),
                               ("polling_runtime",poll_runtime),("polling_publisher",poll_publisher),
                               ("polling_control",poll_control),("mtls_publisher",mtls_publisher),
                               ("mtls_inbound_publisher",mtls_inbound),
                               ("replay_worker",worker),("replay_publisher",publisher),
                               ("private_control_listener",private_listener),("private_control_writer",private_writer)):
                cursor.execute(
                    """INSERT INTO hookstride_data.versioned_billing_role_commission
                       VALUES(%s,%s::regrole::oid,%s,%s,clock_timestamp()+interval '1 hour')""",
                    (kind,login,self.target,"b"*64),
                )
            cursor.execute(
                """INSERT INTO hookstride_data.event_plan_inbound_runtime
                   VALUES(true,%s::regrole::oid,%s,%s,clock_timestamp()-interval '1 second')""",
                (inbound_login,self.target,"b"*64),
            )
        try:
            project=self.project
            workspace=project.account_id
            project.django_admission_epoch=uuid4()
            project.save(update_fields=["django_admission_epoch"])
            endpoint=Endpoint.objects.create(
                project=project,name="Paid transition receiver",url="https://example.com/paid",
            )
            scheduled_endpoint=Endpoint.objects.create(
                project=project,name="Paid scheduled recovery",url="https://example.com/scheduled",
                auto_replay_preference=True,auto_replay_trigger="scheduled_sweeps",
                auto_replay_max_replays=10,
            )
            _,raw=APIKey.issue(project=project,name="Paid transition original key")
            month=timezone.now().astimezone(UTC).date().replace(day=1)
            old=WorkspaceGoAllocation.objects.create(
                workspace_id=workspace,target_id=self.target,source=WorkspaceGoAllocation.Source.FREE,
                epoch=1,month=month,expires_at=timezone.now()+timedelta(hours=1),
                units=50000,project_ids=[str(project.pk)],
            )
            with connection.cursor() as cursor:
                cursor.execute(
                    "UPDATE hookstride_data.projects SET monthly_limit=NULL,config_generation=1,"
                    "delivery_publisher_login=%s::regrole::oid WHERE id=%s",
                    (publisher,project.pk),
                )
                cursor.execute("SELECT hookstride_data.commission_delivery_claim_login("
                               "%s,%s::name,%s::name)",(project.pk,worker,legacy))
                cursor.execute(
                    "UPDATE hookstride_data.projects SET delivery_authority_handoff_epoch=%s,"
                    "delivery_authority_allocation_id=%s,delivery_authority_grant_epoch=%s "
                    "WHERE id=%s",
                    (project.django_admission_epoch,old.pk,old.epoch,project.pk),
                )
                cursor.execute(
                    "INSERT INTO hookstride_data.managed_inbound_authority(project_id,expires_at) "
                    "VALUES(%s,clock_timestamp()+interval '5 minutes')",(project.pk,),
                )
                cursor.execute(
                    """INSERT INTO hookstride_data.workspace_intake_grants
                       (workspace_id,month,allocated,expires_at,allocation_id,allocation_epoch)
                       VALUES(%s,%s,%s,%s,%s,%s)""",
                    (workspace,month,old.units,old.expires_at,old.pk,old.epoch),
                )
                cursor.execute(
                    "INSERT INTO hookstride_data.workspace_intake_grant_projects"
                    "(allocation_id,project_id) VALUES(%s,%s)",(old.pk,project.pk),
                )
                cursor.execute(
                    "INSERT INTO hookstride_data.monthly_usage(project_id,month,accepted) "
                    "VALUES(%s,%s,3)",(project.pk,month),
                )
            # Genuine pre-existing legacy source, established before any
            # typed payment reservation. A new incompatible source is now
            # denied once the paid authority is pending.
            with override_settings(
                WEBHOOK_INGRESS_ENCRYPTION_KEY=base64.urlsafe_b64encode(b"s"*32).decode(),
            ):
                unsupported=IncomingSource.objects.create(
                    project=project,name="Unproved legacy source",provider="mailgun",
                    signing_secret="synthetic-unproved-credential",go_managed=True,
                )
            purchase=self.make_purchase("team",250000)
            self.assertIsNone(purchase.activated_at)
            args={"workspace_id":workspace,"purchase_id":purchase.pk,"target_id":self.target}
            gate="apps.billing.event_plan_runtime.activation_runtime_ready"

            from types import SimpleNamespace

            from apps.billing.event_plan_runtime import activation_runtime_ready
            from apps.billing.runtime_preflight import runtime_preflight

            # The actual full matrix is not commissioned in this focused
            # fixture. A checkout or activation must remain unavailable.
            self.assertFalse(activation_runtime_ready(purchase,self.target))
            # Independently prove the pure physical/source/legacy preflight
            # against actual PG. Only the unrelated global matrix is stubbed.
            with patch(
                "apps.billing.runtime_preflight.operational_evidence",
                return_value=SimpleNamespace(role_and_source_ready=True),
            ):
                self.assertTrue(runtime_preflight(
                    workspace,"b"*64,10,target_id=self.target,project_id=project.pk,
                    plan="team",transfer_legacy=True,
                ))
                self.assertFalse(runtime_preflight(
                    workspace,"b"*64,10,target_id=uuid4(),project_id=project.pk,
                    plan="team",transfer_legacy=True,
                ))
                self.assertFalse(runtime_preflight(
                    workspace,"c"*64,10,target_id=self.target,project_id=project.pk,
                    plan="team",transfer_legacy=True,
                ))
                self.assertFalse(runtime_preflight(
                    workspace,"b"*64,10,target_id=self.target,project_id=uuid4(),
                    plan="team",transfer_legacy=True,
                ))
                with transaction.atomic(),connection.cursor() as cursor:
                    cursor.execute(
                        "UPDATE hookstride_data.projects SET "
                        "config_expires_at=clock_timestamp()-interval '1 second' WHERE id=%s",
                        (project.pk,),
                    )
                    self.assertFalse(runtime_preflight(
                        workspace,"b"*64,10,target_id=self.target,project_id=project.pk,
                        plan="team",transfer_legacy=True,
                    ))
                    transaction.set_rollback(True)
            old.refresh_from_db()
            purchase.refresh_from_db()
            self.assertIsNone(old.consumed)
            self.assertIsNone(purchase.activated_at)


            def original_free_intact():
                purchase.refresh_from_db()
                old.refresh_from_db()
                self.assertIsNone(purchase.activated_at)
                self.assertIsNone(old.consumed)
                with connection.cursor() as cursor:
                    cursor.execute(
                        "SELECT consumed,sealed_at FROM hookstride_data.workspace_intake_grants "
                        "WHERE allocation_id=%s",(old.pk,),
                    )
                    self.assertEqual(cursor.fetchone(),(3,None))
                    cursor.execute(
                        "SELECT versioned_delivery_target_id,versioned_billing_target_id "
                        "FROM hookstride_data.projects WHERE id=%s",(project.pk,),
                    )
                    self.assertEqual(cursor.fetchone(),(None,None))
                    cursor.execute(
                        "SELECT count(*) FROM hookstride_data."
                        "versioned_delivery_configuration_receipt "
                        "WHERE project_id=%s",(project.pk,),
                    )
                    self.assertEqual(cursor.fetchone(),(0,))
                    cursor.execute(
                        "SELECT versioned_activation_xid FROM public.billing_eventplanpurchase "
                        "WHERE id=%s",(purchase.pk,),
                    )
                    self.assertEqual(cursor.fetchone(),(None,))
                    for relation in (
                        "versioned_paid_configuration_witness","versioned_paid_configuration_receipts",
                    ):
                        cursor.execute(f"SELECT count(*) FROM hookstride_data.{relation}")
                        self.assertEqual(cursor.fetchone(),(0,))

            with patch(gate,return_value=True),self.assertRaises(GoEscrowConflict):
                activate_paid_event_plan(**args)
            original_free_intact()
            cfg=connection.settings_dict
            owner_dsn=make_conninfo(host=cfg["HOST"],port=cfg["PORT"],dbname=cfg["NAME"],
                                    user=cfg["USER"],password=cfg["PASSWORD"],sslmode="disable")
            ca=os.environ["HOOKSTRIDE_BILLING_ROUTER_TEST_CA"]
            def tls(login):
                query=urlencode({"sslmode":"verify-full","sslrootcert":ca})
                return (f"postgresql://{login}:synthetic-new-project@{cfg['HOST']}:{cfg['PORT']}/"
                        f"{quote(cfg['NAME'],safe='')}?{query}")
            with connect(owner_dsn,autocommit=True) as target:
                def prepare(workspace_id,target_id,manifest):
                    self.assertEqual((workspace_id,target_id,manifest),(workspace,self.target,"b"*64))
                    _prepare_versioned_workspace_configuration_locked(
                        target,workspace_id=workspace_id,expected_target_id=target_id,
                        worker_login=worker,legacy_login=legacy,publisher_login=publisher,
                        delivery_key=b"d"*32,inbound_key=b"b"*32,
                    )

                def interrupted(*values):
                    prepare(*values)
                    raise GoEscrowConflict("synthetic before final paid commit")

                self.assertFalse(operational_evidence(
                    workspace,self.target,"b"*64,
                ).source_compatible)
                with patch(gate,return_value=True),self.assertRaises(GoEscrowConflict):
                    activate_paid_event_plan(**args,prepare_delivery=prepare)
                original_free_intact()
                unsupported.delete()
                self.assertTrue(operational_evidence(
                    workspace,self.target,"b"*64,
                ).source_compatible)
                with (
                    override_settings(
                        WEBHOOK_INGRESS_ENCRYPTION_KEY=base64.urlsafe_b64encode(b"s"*32).decode(),
                    ),
                    self.assertRaises(DatabaseError) as refused,transaction.atomic(),
                ):
                    IncomingSource.objects.create(
                        project=project,name="New incompatible pending source",provider="mailgun",
                        signing_secret="synthetic-unproved-credential",go_managed=True,
                    )
                self.assertEqual(refused.exception.__cause__.sqlstate,"HSB02")
                with patch(gate,return_value=True),self.assertRaises(GoEscrowConflict):
                    activate_paid_event_plan(**args)
                original_free_intact()
                with patch(gate,return_value=True),self.assertRaises(GoEscrowConflict):
                    activate_paid_event_plan(**args,prepare_delivery=interrupted)
                original_free_intact()
                polling_endpoint=Endpoint.objects.create(
                    project=project,name="Atomic paid polling",url="",transport="polling",
                    auto_replay_epoch=None,auto_replay_preference=False,
                )
                with override_settings(
                    WEBHOOK_INGRESS_ENCRYPTION_KEY=base64.b64encode(b"b"*32).decode(),
                    WEBHOOK_INGRESS_ENABLED=True,
                ):
                    source=IncomingSource.objects.create(
                        project=project,name="Actual atomic paid source",provider="custom",
                        signing_secret="synthetic-versioned-custom-source-secret",go_managed=True,
                    )
                    EventRoute.objects.create(
                        source=source,endpoint=endpoint,event_pattern="fixture.fanout",
                    )
                    # A configured but unobserved scoped publisher cannot be
                    # impersonated by the paid source owner.
                    with patch(gate,return_value=True),self.assertRaises(DatabaseError):
                        activate_paid_event_plan(**args,prepare_delivery=prepare)
                    original_free_intact()
                    with (
                        connect(tls(scope_login),autocommit=True) as scope,
                        connect(tls(inbound_login),autocommit=True) as inbound,
                        connect(tls(router_login),autocommit=True) as router,
                        connect(tls(outbound_login),autocommit=True) as outbound,
                    ):
                        scope.execute(
                            "SELECT * FROM hookstride_data.versioned_billing_connection_identity()",
                        )
                        with self.assertRaises(Error):
                            scope.execute(
                                "SELECT * FROM hookstride_data."
                                "versioned_paid_configuration_witness",
                            )
                        inbound.execute(
                            "SELECT hookstride_data."
                            "versioned_billing_role_heartbeat('inbound',%s,%s)",
                            (self.target,"b"*64),
                        )
                        router.execute(
                            "SELECT hookstride_data.versioned_billing_router_heartbeat(%s,%s)",
                            (self.target,"b"*64),
                        )
                        outbound.execute(
                            "SELECT hookstride_data."
                            "versioned_billing_role_heartbeat('outbound',%s,%s)",
                            (self.target,"b"*64),
                        )
                    # Inbound is now physically ready, but polling still
                    # requires its independent actual runtime and publisher.
                    with patch(gate,return_value=True),self.assertRaises(DatabaseError):
                        activate_paid_event_plan(**args,prepare_delivery=prepare)
                    original_free_intact()
                    with connect(tls(poll_publisher),autocommit=True) as poll_scope:
                        poll_scope.execute(
                            "SELECT * FROM hookstride_data.versioned_billing_connection_identity()",
                        )
                    poll_heartbeat=subprocess.run(
                        [os.environ["HOOKSTRIDE_VERSIONED_OUTBOUND_TEST_BINARY"],
                         "-test.run","^TestActualVersionedPollingPublication$","-test.v"],
                        timeout=30,check=False,capture_output=True,text=True,
                        env={
                            "PATH":os.defpath,"RUNNER_ENVIRONMENT":"github-hosted",
                            "HOOKSTRIDE_VERSIONED_POLLING_DSN":tls(poll_runtime),
                            "HOOKSTRIDE_VERSIONED_POLLING_TARGET":str(self.target),
                            "HOOKSTRIDE_VERSIONED_POLLING_MODE":"heartbeat",
                        },
                    )
                    self.assertEqual(poll_heartbeat.returncode,0,poll_heartbeat.stdout[-3000:])
                    self.assertIn("--- PASS: TestActualVersionedPollingPublication",
                                  poll_heartbeat.stdout)
                    with connect(tls(poll_control),autocommit=True) as control:
                        self.assertEqual(control.execute(
                            "SELECT hookstride_data.polling_control_ready(%s)",(self.target,),
                        ).fetchone(),(True,))
                    with (
                        patch(gate,return_value=True),
                        self.assertRaisesMessage(
                            DatabaseError,"paid replay actual worker not ready",
                        ),
                    ):
                        activate_paid_event_plan(**args,prepare_delivery=prepare)
                    original_free_intact()
                    with connection.cursor() as cursor:
                        cursor.execute(
                            "SELECT delivery_authority_epoch FROM hookstride_data.projects "
                            "WHERE id=%s",(project.pk,),
                        )
                        worker_epoch=cursor.fetchone()[0]
                    with connect(tls(worker),autocommit=True) as actual_worker:
                        actual_worker.execute(
                            "SELECT set_config('hookstride.delivery_epoch',%s,false)",
                            (str(worker_epoch),),
                        )
                        self.assertEqual(actual_worker.execute(
                            "SELECT hookstride_data.refresh_versioned_replay_worker()",
                        ).fetchone(),(True,))
                    with (
                        patch(gate,return_value=True),
                        self.assertRaisesMessage(
                            DatabaseError,"actual paid scope publisher not ready",
                        ),
                    ):
                        activate_paid_event_plan(**args,prepare_delivery=prepare)
                    original_free_intact()
                    with connect(tls(publisher),autocommit=True) as actual_publisher:
                        actual_publisher.execute(
                            "SELECT * FROM hookstride_data.versioned_billing_connection_identity()",
                        )
                    with patch(gate,return_value=True):
                        purchase=activate_paid_event_plan(**args,prepare_delivery=prepare)
            self.assertIsNotNone(purchase.activated_at)
            self._exercise_versioned_private_control_source(project,workspace,router_login,tls)
            from apps.destinations.auto_replay import runtime_replay_receipt

            project.refresh_from_db()
            receipt=runtime_replay_receipt(project,"team")
            self.assertIsNotNone(receipt)
            self.assertEqual(set(receipt.policies),{str(endpoint.pk),str(scheduled_endpoint.pk)})
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT cap FROM hookstride_data.scheduled_replay_projection "
                    "WHERE project_id=%s AND destination_id=%s",
                    (project.pk,scheduled_endpoint.pk),
                )
                self.assertEqual(cursor.fetchone(),(10,))
                cursor.execute(
                    "SELECT cap,plan FROM hookstride_data.recovery_replay_projection "
                    "WHERE project_id=%s AND destination_id=%s",
                    (project.pk,endpoint.pk),
                )
                self.assertEqual(cursor.fetchone(),(1,"team"))
            with (
                self.assertRaises(DatabaseError),transaction.atomic(),connection.cursor() as cursor,
            ):
                cursor.execute(
                    "SELECT hookstride_data.publish_scheduled_replay(%s,%s,'[]'::jsonb)",
                    (project.pk,receipt.versioned_generation),
                )
            self.assertEqual(purchase.period_ends_at-purchase.period_starts_at,timedelta(hours=720))
            old.refresh_from_db()
            self.assertEqual(old.consumed,3)
            self.assertEqual(old.project_usage,{str(project.pk):3})
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT hookstride_data."
                    "versioned_paid_activation_configuration_ready(%s,%s,%s)",
                    (workspace,self.target,"b"*64),
                )
                self.assertEqual(cursor.fetchone(),(True,))
            with connection.cursor() as cursor:
                cursor.execute(
                    """SELECT c.activation_xid=p.versioned_activation_xid,
                              c.activation_digest=p.activation_digest,c.completed_at>=p.activated_at
                       FROM hookstride_data.versioned_paid_configuration_receipts c
                       JOIN public.billing_eventplanpurchase p ON p.id=c.source_id
                       WHERE c.family='event_plan' AND p.id=%s""",(purchase.pk,),
                )
                self.assertEqual(cursor.fetchone(),(True,True,True))
            with (
                self.assertRaises(DatabaseError),transaction.atomic(),connection.cursor() as cursor,
            ):
                cursor.execute("SELECT hookstride_data.begin_paid_configuration(%s,%s,%s)",
                               (workspace,self.target,"b"*64))
            with (
                connect(tls(router_login),autocommit=True) as router,
                connect(tls(outbound_login),autocommit=True) as outbound,
            ):
                router.execute("SELECT hookstride_data.versioned_billing_router_heartbeat(%s,%s)",
                               (self.target,"b"*64))
                outbound.execute(
                    "SELECT hookstride_data.versioned_billing_role_heartbeat('outbound',%s,%s)",
                    (self.target,"b"*64),
                )
            result=subprocess.run(
                [os.environ["HOOKSTRIDE_VERSIONED_OUTBOUND_TEST_BINARY"],
                 "-test.run","^TestVersionedNewProjectCommissionHTTPS$","-test.v"],
                timeout=30,check=False,capture_output=True,text=True,
                env={
                    "PATH":os.defpath,"RUNNER_ENVIRONMENT":"github-hosted",
                    "HOOKSTRIDE_NEW_PROJECT_ROUTER_DSN":tls(router_login),
                    "HOOKSTRIDE_NEW_PROJECT_OUTBOUND_DSN":tls(outbound_login),
                    "HOOKSTRIDE_NEW_PROJECT_TOKEN":raw,
                    "HOOKSTRIDE_NEW_PROJECT_DESTINATION":str(endpoint.pk),
                    "HOOKSTRIDE_NEW_PROJECT_MODE":"funded",
                },
            )
            self.assertEqual(result.returncode,0,result.stdout[-3000:])
            self.assertIn("--- PASS: TestVersionedNewProjectCommissionHTTPS",result.stdout)
            inbound_result=subprocess.run(
                [os.environ["HOOKSTRIDE_VERSIONED_OUTBOUND_TEST_BINARY"],
                 "-test.run","^TestVersionedInboundRestrictedHTTPS$","-test.v"],
                timeout=40,check=False,capture_output=True,text=True,
                env={
                    "PATH":os.defpath,"RUNNER_ENVIRONMENT":"github-hosted",
                    "HOOKSTRIDE_VERSIONED_INBOUND_TEST_DSN":tls(inbound_login),
                    "HOOKSTRIDE_VERSIONED_INBOUND_SOURCE":str(source.pk),
                    "HOOKSTRIDE_VERSIONED_INBOUND_FOREIGN_SOURCE":str(uuid4()),
                    "HOOKSTRIDE_VERSIONED_INBOUND_FOREIGN_DESTINATION":str(uuid4()),
                    "HOOKSTRIDE_VERSIONED_INBOUND_MODE":"paid-atomic",
                },
            )
            self.assertEqual(inbound_result.returncode,0,inbound_result.stdout[-3000:])
            self.assertIn("--- PASS: TestVersionedInboundRestrictedHTTPS",inbound_result.stdout)
            polling_intake=subprocess.run(
                [os.environ["HOOKSTRIDE_VERSIONED_OUTBOUND_TEST_BINARY"],
                 "-test.run","^TestVersionedNewProjectCommissionHTTPS$","-test.v"],
                timeout=30,check=False,capture_output=True,text=True,
                env={
                    "PATH":os.defpath,"RUNNER_ENVIRONMENT":"github-hosted",
                    "HOOKSTRIDE_NEW_PROJECT_ROUTER_DSN":tls(router_login),
                    "HOOKSTRIDE_NEW_PROJECT_OUTBOUND_DSN":tls(outbound_login),
                    "HOOKSTRIDE_NEW_PROJECT_TOKEN":raw,
                    "HOOKSTRIDE_NEW_PROJECT_DESTINATION":str(polling_endpoint.pk),
                    "HOOKSTRIDE_NEW_PROJECT_MODE":"funded-polling",
                },
            )
            self.assertEqual(polling_intake.returncode,0,polling_intake.stdout[-3000:])
            self.assertIn("--- PASS: TestVersionedNewProjectCommissionHTTPS",
                          polling_intake.stdout)
            with connection.cursor() as cursor:
                cursor.execute(
                    """SELECT q.group_limit,c.id,i.event_id
                       FROM hookstride_data.event_plan_polling_projection q
                       JOIN hookstride_data.polling_consumers c ON c.project_id=q.project_id
                       JOIN hookstride_data.polling_items i ON i.project_id=c.project_id
                         AND i.destination_id=c.destination_id
                       WHERE q.project_id=%s AND c.destination_id=%s AND c.name='default'""",
                    (project.pk,polling_endpoint.pk),
                )
                capacity,consumer,event_id=cursor.fetchone()
                self.assertEqual(capacity,10)
            with connect(tls(poll_control),autocommit=True) as ctl:
                self.assertEqual(ctl.execute(
                    "SELECT hookstride_data.polling_project_capability(%s,%s,%s,%s)",
                    (self.target,workspace,project.pk,project.django_admission_epoch),
                ).fetchone(),(10,))
                ctl.execute(
                    "SELECT hookstride_data.polling_control_issue(%s,%s,%s,%s,%s,true,true,"
                    "clock_timestamp()+interval '1 hour')",
                    (project.pk,polling_endpoint.pk,consumer,
                     hashlib.sha256(("whpc_"+"a"*64).encode()).digest(),"whpc_aaaaaaaa...aaaa"),
                )
            poll_result=subprocess.run(
                [os.environ["HOOKSTRIDE_VERSIONED_OUTBOUND_TEST_BINARY"],
                 "-test.run","^TestActualVersionedPollingPublication$","-test.v"],
                timeout=30,check=False,capture_output=True,text=True,
                env={
                    "PATH":os.defpath,"RUNNER_ENVIRONMENT":"github-hosted",
                    "HOOKSTRIDE_VERSIONED_POLLING_DSN":tls(poll_runtime),
                    "HOOKSTRIDE_VERSIONED_POLLING_TARGET":str(self.target),
                    "HOOKSTRIDE_VERSIONED_POLLING_MODE":"atomic",
                    "HOOKSTRIDE_VERSIONED_POLLING_PROJECT":str(project.pk),
                    "HOOKSTRIDE_VERSIONED_POLLING_DESTINATION":str(polling_endpoint.pk),
                    "HOOKSTRIDE_VERSIONED_POLLING_CONSUMER":str(consumer),
                    "HOOKSTRIDE_VERSIONED_POLLING_EVENT":str(event_id),
                },
            )
            self.assertEqual(poll_result.returncode,0,poll_result.stdout[-3000:])
            self.assertIn("--- PASS: TestActualVersionedPollingPublication",poll_result.stdout)
            with connection.cursor() as cursor:
                cursor.execute("SELECT count(*),sum(units) FROM hookstride_data."
                               "event_plan_meter_receipts "
                               "WHERE workspace_id=%s",(workspace,))
                self.assertEqual(cursor.fetchone(),(4,5))

            # A second paid purchase must atomically preserve an already
            # authorized Team client's and receiver's distinct mTLS audiences.
            from apps.destinations.models import EndpointMTLSCredential, InboundMTLSCredential
            from apps.destinations.mtls_credentials import (
                encrypt_client_identity,
                receiver_url_digest,
                validate_client_identity,
            )
            from apps.destinations.mtls_entitlement import binding_fields, mtls_contract
            from tests.test_destination_mtls_preparation import identity

            with override_settings(
                WEBHOOK_INGRESS_ENCRYPTION_KEY=base64.b64encode(b"b"*32).decode(),
                WEBHOOK_INGRESS_ENABLED=True,
            ):
                authority=mtls_contract(project)
                self.assertIsNotNone(authority)
                binding=binding_fields(authority)
                self.assertEqual(binding["versioned_purchase_id"],purchase.pk)
                protected=Endpoint.objects.create(
                    project=project,name="Required paid TLS",url="https://receiver.example/receive",
                    auto_replay_preference=False,
                )
                material=identity()
                metadata=validate_client_identity(**material,now=timezone.now())
                generation=uuid4()
                EndpointMTLSCredential.objects.create(
                    endpoint=protected,**binding,generation=generation,
                    required_at=timezone.now(),certificate_fingerprint=metadata.fingerprint,
                    receiver_url_digest=receiver_url_digest(protected.url),
                    valid_from=metadata.valid_from,valid_until=metadata.valid_until,
                    credential_ciphertext=encrypt_client_identity(
                        protected,generation,**material,**binding,
                    ),
                )
                credential=InboundMTLSCredential.objects.create(
                    project=project,account_id=workspace,
                    environment="production",name="Synthetic client audience",
                    external_digest="a"*64,internal_digest="c"*64,masked_key="whmtls_fixture",
                    certificate_fingerprint=metadata.fingerprint,
                    certificate_expires_at=metadata.valid_until,
                    expires_at=min(metadata.valid_until,authority.valid_until),**binding,
                )
                with (
                    self.assertRaisesMessage(
                        DatabaseError,"versioned lineage configuration unavailable",
                    ),
                    transaction.atomic(),connection.cursor() as cursor,
                ):
                    cursor.execute(
                        "UPDATE hookstride_data.projects SET "
                        "versioned_billing_target_id=versioned_billing_target_id WHERE id=%s",
                        (project.pk,),
                    )
                topup=self.make_purchase("flex",25000)
                topup_args={"workspace_id":workspace,"purchase_id":topup.pk,
                            "target_id":self.target}
                with connect(owner_dsn,autocommit=True) as target:
                    # Existing source credential cannot be made payable by
                    # pretending a yet-unobserved service role is online.
                    with (
                        patch(gate,return_value=True),
                        self.assertRaisesMessage(
                            DatabaseError,"actual paid scope publisher not ready",
                        ),
                    ):
                        activate_paid_event_plan(**topup_args,prepare_delivery=prepare)
                    topup.refresh_from_db()
                    self.assertIsNone(topup.activated_at)
                    with connect(tls(mtls_publisher),autocommit=True) as role:
                        role.execute(
                            "SELECT * FROM hookstride_data.versioned_billing_connection_identity()",
                        )
                    with (
                        patch(gate,return_value=True),
                        self.assertRaisesMessage(
                            DatabaseError,"actual paid scope publisher not ready",
                        ),
                    ):
                        activate_paid_event_plan(**topup_args,prepare_delivery=prepare)
                    topup.refresh_from_db()
                    self.assertIsNone(topup.activated_at)
                    with connect(tls(mtls_inbound),autocommit=True) as role:
                        role.execute(
                            "SELECT * FROM hookstride_data.versioned_billing_connection_identity()",
                        )
                    with patch(gate,return_value=True):
                        topup=activate_paid_event_plan(**topup_args,prepare_delivery=prepare)
                self.assertIsNotNone(topup.activated_at)
                with connection.cursor() as cursor:
                    cursor.execute(
                        "SELECT hookstride_data.versioned_mtls_delivery_current(%s,%s)",
                        (project.pk,protected.pk),
                    )
                    self.assertEqual(cursor.fetchone(),(True,))
                    cursor.execute(
                        "SELECT authority_id,authority_binding "
                        "FROM hookstride_data.versioned_mtls_current_binding(%s,%s,%s,%s)",
                        (bytes.fromhex(credential.external_digest),
                         bytes.fromhex(credential.certificate_fingerprint),self.target,"b"*64),
                    )
                    self.assertEqual(cursor.fetchone(),(purchase.pk,purchase.activation_digest))
                    cursor.execute(
                        "SELECT authority_id,leaf_fingerprint "
                        "FROM hookstride_data.versioned_mtls_delivery_receipt WHERE "
                        "project_id=%s AND destination_id=%s",
                        (project.pk,protected.pk),
                    )
                    self.assertEqual(cursor.fetchone(),(purchase.pk,metadata.fingerprint))
                    cursor.execute(
                        "SELECT count(*) FROM hookstride_data."
                        "versioned_paid_owner_projection_witness",
                    )
                    self.assertEqual(cursor.fetchone(),(0,))
                    cursor.execute(
                        "SELECT count(*),sum(units) FROM "
                        "hookstride_data.event_plan_meter_receipts WHERE workspace_id=%s",
                        (workspace,),
                    )
                    self.assertEqual(cursor.fetchone(),(4,5))
            self._exercise_private_proof(project,workspace,tls(private_listener),tls(private_writer))
            self._exercise_private_http(project,workspace,tls(base_login),
                                        tls(private_listener),tls(private_writer))
            self._exercise_private_bridge(project)
            self._exercise_private_replay(project,workspace,tls(base_login),
                                          tls(private_listener),tls(private_writer))
            self._exercise_private_wire(tls(base_login),tls(private_listener),tls(private_writer))
            self._exercise_verified_sandbox_evidence(project,workspace)
        finally:
            with connection.cursor() as cursor:
                for login in roles:
                    cursor.execute(f"DROP OWNED BY {login}")
                    cursor.execute(f"DROP ROLE {login}")


    def _exercise_private_proof(self, project, workspace, listener_dsn, writer_dsn):
        import json

        from psycopg.types.json import Jsonb
        from rest_framework.request import Request
        from rest_framework.test import APIRequestFactory

        from apps.controlplane.models import ControlToken
        from apps.destinations.models import VersionedControlVerifier
        from apps.events.versioned_control_command import DOMAIN, prepare_command, signer

        token, raw_token = ControlToken.issue(
            user=self.owner, name="Dashboard session",
            expires_at=timezone.now()+timedelta(hours=1),
            mfa_verified=True, login_method="email_code",
        )
        request = Request(APIRequestFactory().post(
            "/private-fixture/", HTTP_AUTHORIZATION="Bearer "+raw_token,
        ))
        request.user = self.owner
        request.auth = token
        endpoint = Endpoint.objects.filter(project=project,is_active=True,transport="http").first()
        payload = '{"x":"'+'a'*65529+'"}'
        self.assertEqual(len(payload.encode()),65537)
        request_id = uuid4()
        with override_settings(SECRET_KEY="synthetic-control-signing-root-"+"x"*64):
            key_id, private = signer()
            VersionedControlVerifier.objects.update_or_create(
                pk=1, defaults={"public_key":private.public_key().public_bytes_raw()},
            )
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT hookstride_data.publish_versioned_private_control_verifier(%s,%s)",
                    (self.target,"b"*64),
                )
                self.assertEqual(cursor.fetchone(),(True,))
            body, observed_key, signature = prepare_command(
                request,project.pk,action="studio",request_id=request_id,destination_id=endpoint.pk,
                event_type="fixture.private",payload_json=payload,
            )
            self.assertEqual(observed_key,key_id)
            private.public_key().verify(base64.urlsafe_b64decode(signature+"=="),DOMAIN+body)
        command = json.loads(body)
        canonical = json.dumps(
            [{"endpoint":str(endpoint.pk),"event_type":"fixture.private","payload":json.loads(payload)}],
            separators=(",",":"),sort_keys=True,
        )
        raw = Jsonb({str(endpoint.pk):payload})
        observe = "SELECT hookstride_data.versioned_private_control_observe(%s,%s,%s,NULL)"
        accept = "SELECT * FROM hookstride_data.versioned_private_control_accept(%s,%s,%s,NULL)"
        args = (Jsonb(command),hashlib.sha256(body).digest(),key_id)
        with (
            connect(listener_dsn,autocommit=True) as listener,
            connect(writer_dsn,autocommit=True) as writer,
        ):
            self.assertEqual(bytes(listener.execute(
                "SELECT public_key FROM hookstride_data.versioned_private_control_read_verifier()",
            ).fetchone()[0]),private.public_key().public_bytes_raw())
            with self.assertRaises(Error):
                writer.execute(observe,args)
            nonce = listener.execute(observe,args).fetchone()[0]
            with self.assertRaises(Error):
                listener.execute(accept,(nonce,canonical,raw))
            with self.assertRaises(Error):
                writer.execute(accept,(nonce,canonical,Jsonb({str(endpoint.pk):"{}"})))
            accepted = writer.execute(accept,(nonce,canonical,raw)).fetchone()
            self.assertFalse(accepted[1])
            self.assertIsNone(accepted[3])
            with self.assertRaises(Error):
                writer.execute(accept,(nonce,canonical,raw))
            duplicate_nonce = listener.execute(observe,args).fetchone()[0]
            duplicate = writer.execute(accept,(duplicate_nonce,canonical,raw)).fetchone()
            self.assertTrue(duplicate[1])
            self.assertEqual(duplicate[0],accepted[0])
            revoked_nonce = listener.execute(observe,args).fetchone()[0]
            ControlToken.objects.filter(pk=token.pk).update(is_active=False)
            with self.assertRaises(Error):
                writer.execute(accept,(revoked_nonce,canonical,raw))
            with self.assertRaises(Error):
                listener.execute(observe,args)
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT count(*),sum(units) FROM hookstride_data.event_plan_meter_receipts "
                "WHERE workspace_id=%s",
                (workspace,),
            )
            self.assertEqual(cursor.fetchone(),(5,7))
            cursor.execute("SELECT count(*) FROM hookstride_data.versioned_private_control_marker")
            self.assertEqual(cursor.fetchone(),(0,))

    def _exercise_private_http(self, project, workspace, base_dsn, listener_dsn, writer_dsn):
        from rest_framework.request import Request
        from rest_framework.test import APIRequestFactory

        from apps.controlplane.models import ControlToken
        from apps.events.versioned_control_command import prepare_command

        token,raw=ControlToken.issue(
            user=self.owner,name="Dashboard session",expires_at=timezone.now()+timedelta(hours=1),
            mfa_verified=True,login_method="email_code",
        )
        request=Request(APIRequestFactory().post(
            "/private-fixture/",HTTP_AUTHORIZATION="Bearer "+raw,
        ))
        request.user=self.owner
        request.auth=token
        endpoint=Endpoint.objects.filter(project=project,is_active=True,transport="http").first()
        with override_settings(SECRET_KEY="synthetic-control-signing-root-"+"x"*64):
            body,key_id,proof=prepare_command(
                request,project.pk,action="quick",request_id=uuid4(),destination_id=endpoint.pk,
            )
            result=subprocess.run(
                [os.environ["HOOKSTRIDE_VERSIONED_OUTBOUND_TEST_BINARY"],
                 "-test.run","^TestVersionedPrivateControlActualHTTPS$","-test.v"],
                timeout=14,check=False,capture_output=True,text=True,
                env={
                    "PATH":os.defpath,"RUNNER_ENVIRONMENT":"github-hosted",
                    "HOOKSTRIDE_PRIVATE_CONTROL_SYNTHETIC_BODY":base64.b64encode(body).decode(),
                    "HOOKSTRIDE_PRIVATE_CONTROL_SYNTHETIC_KEYID":key_id,
                    "HOOKSTRIDE_PRIVATE_CONTROL_SYNTHETIC_SIGNATURE":proof,
                    "HOOKSTRIDE_PRIVATE_CONTROL_BASE_DSN":base_dsn,
                    "HOOKSTRIDE_PRIVATE_CONTROL_LISTENER_DSN":listener_dsn,
                    "HOOKSTRIDE_PRIVATE_CONTROL_WRITER_DSN":writer_dsn,
                },
            )
            self.assertEqual(result.returncode,0,result.stdout[-2500:])
            self.assertIn("--- PASS: TestVersionedPrivateControlActualHTTPS",result.stdout)
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT count(*),sum(units) FROM hookstride_data.event_plan_meter_receipts "
                "WHERE workspace_id=%s",(workspace,),
            )
            self.assertEqual(cursor.fetchone(),(6,8))



    def _exercise_private_bridge(self, project):
        import json

        import httpx
        from rest_framework.test import APIRequestFactory, force_authenticate

        from apps.controlplane.models import ControlToken
        from apps.destinations.go_studio_session import GoStudioSessionView
        from apps.destinations.go_test import TEST_STUDIO_WORKFLOW
        from apps.events.versioned_control_bridge import CONTRACT
        from apps.events.versioned_control_command import DOMAIN, signer

        token,raw=ControlToken.issue(
            user=self.owner,name="Dashboard session",expires_at=timezone.now()+timedelta(hours=1),
            mfa_verified=True,login_method="email_code",
        )
        endpoint=Endpoint.objects.filter(project=project,is_active=True,transport="http").first()
        accepted_id=uuid4()
        quick_id,studio_id=uuid4(),uuid4()
        calls=[]

        def respond(request):
            self.assertEqual(
                str(request.url),"http://hookstride-go-dashboard:8092/internal/v2/dashboard-control/",
            )
            self.assertNotIn("Authorization",request.headers)
            self.assertNotIn(raw.encode(),request.content)
            key_id,private=signer()
            self.assertEqual(request.headers["X-Hookstride-Control-Key"],key_id)
            signature=request.headers["X-Hookstride-Control-Proof"]
            private.public_key().verify(
                base64.urlsafe_b64decode(signature+"=="),DOMAIN+request.content,
            )
            command=json.loads(request.content)
            self.assertEqual(command["destination"],str(endpoint.pk))
            calls.append(command["action"])
            receipt={key:command[key] for key in (
                "project","workspace","target","manifest","handoff","generation","request_id",
                "destination",
            )}
            receipt["contract"]=CONTRACT
            if command["action"]=="studio_capability":
                receipt["single"]=True
                status=200
            elif command["action"]=="quick":
                self.assertEqual(command["request_id"],str(quick_id))
                receipt.update(id=str(accepted_id),status="pending",credit_hold_expires_at=None,
                               event_type=command["event_type"])
                status=201
            else:
                self.assertEqual(command["action"],"studio")
                self.assertEqual(command["request_id"],str(studio_id))
                self.assertEqual(command["payload_json"],'{"sample":1}')
                receipt.update(
                    id=str(accepted_id),status="held_for_credits",event_type=command["event_type"],
                    credit_hold_expires_at=(timezone.now()+timedelta(hours=24)).isoformat(),
                )
                status=202
            return httpx.Response(status,headers={
                "X-Hookstride-Data-Plane":"go","X-Hookstride-Versioned-Control-V1":"1",
            },stream=httpx.ByteStream(json.dumps(receipt).encode("utf-8")))

        def api_request(method,data=None):
            factory=APIRequestFactory()
            if method=="GET":
                request=factory.get("/private-fixture/",HTTP_AUTHORIZATION="Bearer "+raw)
            else:
                request=factory.post(
                    "/private-fixture/",data,format="json",HTTP_AUTHORIZATION="Bearer "+raw,
                )
            force_authenticate(request,user=self.owner,token=token)
            return request

        with (
            override_settings(SECRET_KEY="synthetic-control-signing-root-"+"x"*64),
            patch(
                "apps.events.versioned_control_bridge._client",
                side_effect=lambda: httpx.AsyncClient(
                    transport=httpx.MockTransport(respond),follow_redirects=False,
                ),
            ),
        ):
            quick=GoStudioSessionView.as_view(quick=True)
            self.assertEqual(quick(api_request("GET"),project.pk,endpoint.pk).status_code,200)
            response=quick(
                api_request("POST",{"request_id":str(quick_id)}),project.pk,endpoint.pk,
            )
            self.assertEqual(response.status_code,202)
            self.assertEqual(response.data["id"],str(accepted_id))
            response=GoStudioSessionView.as_view()(
                api_request("POST",{
                    "request_id":str(studio_id),"workflow":TEST_STUDIO_WORKFLOW,
                    "event_type":"fixture.studio","payload_json":'{"sample":1}',
                }),project.pk,endpoint.pk,
            )
            self.assertEqual(response.status_code,202)
            self.assertEqual(response.data["status"],"held_for_credits")
            self.assertIn("credit_hold_expires_at",response.data)
        self.assertEqual(calls,["studio_capability","quick","studio"])

    def _exercise_private_wire(self, base_dsn, listener_dsn, writer_dsn):
        import json

        from apps.events.versioned_control_wire import confirm_wire_receipt, prepare_wire_challenge

        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT hookstride_data.versioned_private_control_wire_current(%s,%s)",
                (self.target,"b"*64),
            )
            self.assertEqual(cursor.fetchone(),(False,))
        with (
            self.assertRaises(DatabaseError),transaction.atomic(),connection.cursor() as cursor,
        ):
            cursor.execute(
                """INSERT INTO hookstride_data.versioned_private_control_wire_receipt
                   VALUES(true,%s,%s,%s,%s,1,2,clock_timestamp(),
                          clock_timestamp()+interval '90 seconds',clock_timestamp())""",
                (uuid4(),self.target,"b"*64,"d"*64),
            )
        with override_settings(SECRET_KEY="synthetic-control-signing-root-"+"x"*64):
            command,body,key_id,proof=prepare_wire_challenge()
            result=subprocess.run(
                [os.environ["HOOKSTRIDE_VERSIONED_OUTBOUND_TEST_BINARY"],
                 "-test.run","^TestVersionedPrivateControlActualHTTPS$","-test.v"],
                timeout=14,check=False,capture_output=True,text=True,
                env={
                    "PATH":os.defpath,"RUNNER_ENVIRONMENT":"github-hosted",
                    "HOOKSTRIDE_PRIVATE_CONTROL_SYNTHETIC_BODY":base64.b64encode(body).decode(),
                    "HOOKSTRIDE_PRIVATE_CONTROL_SYNTHETIC_KEYID":key_id,
                    "HOOKSTRIDE_PRIVATE_CONTROL_SYNTHETIC_SIGNATURE":proof,
                    "HOOKSTRIDE_PRIVATE_CONTROL_BASE_DSN":base_dsn,
                    "HOOKSTRIDE_PRIVATE_CONTROL_LISTENER_DSN":listener_dsn,
                    "HOOKSTRIDE_PRIVATE_CONTROL_WRITER_DSN":writer_dsn,
                },
            )
            self.assertEqual(result.returncode,0,result.stdout[-2500:])
            rows=[line.split("WIRE_RECEIPT_JSON:",1)[1] for line in result.stdout.splitlines()
                  if "WIRE_RECEIPT_JSON:" in line]
            self.assertEqual(len(rows),1)
            receipt=json.loads(rows[0])
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT hookstride_data.versioned_private_control_wire_current(%s,%s)",
                    (self.target,"b"*64),
                )
                self.assertEqual(cursor.fetchone(),(False,))
            self.assertFalse(confirm_wire_receipt(command,key_id,dict(receipt,challenge=str(uuid4()))))
            self.assertTrue(confirm_wire_receipt(command,key_id,receipt))
            self.assertFalse(confirm_wire_receipt(command,key_id,receipt))
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT hookstride_data.versioned_private_control_wire_current(%s,%s)",
                    (self.target,"b"*64),
                )
                self.assertEqual(cursor.fetchone(),(True,))
                cursor.execute(
                    "SELECT available FROM "
                    "hookstride_data.versioned_billing_operational_status(%s,%s)"
                    " WHERE component='private_control_wire'",
                    (self.target,"b"*64),
                )
                self.assertEqual(cursor.fetchone(),(True,))

    def _exercise_private_replay(self, project, workspace, base_dsn, listener_dsn, writer_dsn):
        from rest_framework.request import Request
        from rest_framework.test import APIRequestFactory

        from apps.controlplane.models import ControlToken
        from apps.events.versioned_control_command import prepare_command

        token,raw=ControlToken.issue(
            user=self.owner,name="Dashboard session",expires_at=timezone.now()+timedelta(hours=1),
            mfa_verified=True,login_method="email_code",
        )
        request=Request(APIRequestFactory().post(
            "/private-fixture/",HTTP_AUTHORIZATION="Bearer "+raw,
        ))
        request.user=self.owner
        request.auth=token
        # These are actual funded wire events. Their terminal receiver state
        # is a disposable fixture; the subsequent replay is real HTTPS+SQL.
        with connection.cursor() as cursor:
            cursor.execute(
                """SELECT e.id,(octet_length(e.payload::text)+65535)/65536
                   FROM hookstride_data.events e
                   JOIN hookstride_data.event_plan_meter_receipts r ON r.receipt_id=e.id
                     AND r.project_id=e.project_id AND r.workspace_id=%s
                   WHERE e.project_id=%s AND e.status='pending'
                     AND e.event_type IN('fixture.private','webhook.test')
                   ORDER BY e.event_type LIMIT 2""",
                (workspace,project.pk),
            )
            rows=cursor.fetchall()
            self.assertEqual(len(rows),2)
            cursor.execute(
                "UPDATE hookstride_data.events SET status='failed' "
                "WHERE id IN(%s,%s) AND project_id=%s",
                (rows[0][0],rows[1][0],project.pk),
            )
            self.assertEqual(cursor.rowcount,2)
        with override_settings(SECRET_KEY="synthetic-control-signing-root-"+"x"*64):
            for selection in (
                {"action":"replay","source_event_id":rows[0][0]},
                {"action":"bulk_replay","source_event_ids":[row[0] for row in rows]},
            ):
                body,key_id,proof=prepare_command(
                    request,project.pk,request_id=uuid4(),**selection,
                )
                result=subprocess.run(
                    [os.environ["HOOKSTRIDE_VERSIONED_OUTBOUND_TEST_BINARY"],
                     "-test.run","^TestVersionedPrivateControlActualHTTPS$","-test.v"],
                    timeout=14,check=False,capture_output=True,text=True,
                    env={
                        "PATH":os.defpath,"RUNNER_ENVIRONMENT":"github-hosted",
                        "HOOKSTRIDE_PRIVATE_CONTROL_SYNTHETIC_BODY":base64.b64encode(body).decode(),
                        "HOOKSTRIDE_PRIVATE_CONTROL_SYNTHETIC_KEYID":key_id,
                        "HOOKSTRIDE_PRIVATE_CONTROL_SYNTHETIC_SIGNATURE":proof,
                        "HOOKSTRIDE_PRIVATE_CONTROL_BASE_DSN":base_dsn,
                        "HOOKSTRIDE_PRIVATE_CONTROL_LISTENER_DSN":listener_dsn,
                        "HOOKSTRIDE_PRIVATE_CONTROL_WRITER_DSN":writer_dsn,
                    },
                )
                self.assertEqual(result.returncode,0,result.stdout[-2500:])
                self.assertIn("--- PASS: TestVersionedPrivateControlActualHTTPS",result.stdout)
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT count(*),sum(units) FROM hookstride_data.event_plan_meter_receipts "
                "WHERE workspace_id=%s",(workspace,),
            )
            self.assertEqual(cursor.fetchone(),(9,8+rows[0][1]*2+rows[1][1]))

    def _exercise_verified_sandbox_evidence(self, project, workspace):
        from apps.billing.models import EventPlanCheckoutPolicy, VersionedPaymentSandboxEvidence
        from apps.billing.payment_sandbox_evidence import (
            payment_domain_matches,
            sandbox_policy_valid,
            verify_existing_sandbox_payment,
        )
        from apps.billing.pricing_preview_api import pricing_catalog_revision
        from apps.billing.renewal import checkout_integration_identity
        from apps.billing.usd_fx import FX_NAME

        reference="synthetic-sandbox-verified-20261228"
        payment={
            "reference":reference,"id":901234,"domain":"test","status":"success",
            "amount":5000,"currency":"GHS",
            "paid_at":(timezone.now()-timedelta(minutes=1)).isoformat(),
            "customer":{"email":"synthetic-private@example.invalid"},
        }
        with (
            override_settings(PAYSTACK_SECRET_KEY="sk_test_synthetic_fixture_123456789",
                              SECRET_KEY="synthetic-runtime-sandbox-key-"+"x"*64),
            patch(
                "apps.billing.payment_sandbox_evidence._fetch_test_payment",return_value=payment,
            ) as fetch,
        ):
            evidence=verify_existing_sandbox_payment(reference,5000,"b"*64)
            fetch.assert_called_once_with(reference)
            evidence.refresh_from_db()
            self.assertNotEqual(evidence.reference_digest,reference)
            self.assertEqual(
                (evidence.amount_minor,evidence.currency,evidence.provider_domain),(5000,"GHS","test"),
            )
            self.assertFalse(hasattr(evidence,"customer"))
            self.assertEqual(VersionedPaymentSandboxEvidence.objects.count(),1)
            with self.assertRaises(ValueError):
                verify_existing_sandbox_payment(reference,5000,"b"*64)
            fetch.return_value={**payment,"domain":"live"}
            with self.assertRaises(ValueError):
                verify_existing_sandbox_payment(reference,5000,"b"*64)
            fetch.return_value={**payment,"amount":5001}
            with self.assertRaises(ValueError):
                verify_existing_sandbox_payment(reference,5000,"b"*64)
            self.assertEqual(VersionedPaymentSandboxEvidence.objects.count(),1)
            now=timezone.now()
            policy=EventPlanCheckoutPolicy.objects.create(
                plan_code="flex",revision=99,approval_reference="synthetic-verified-sandbox",
                approved_at=now,effective_from=now,effective_until=now+timedelta(hours=1),
                catalog_revision=pricing_catalog_revision(),terms_version="synthetic-bound-sandbox",
                settlement_currency="GHS",fx_source=FX_NAME,tax_mode="included_as_quoted",
                integration_identity=checkout_integration_identity(),runtime_manifest_digest="b"*64,
                gateway_domain="test",sandbox_evidence=evidence,
            )
            self.assertTrue(sandbox_policy_valid(policy))
            self.assertTrue(payment_domain_matches(policy,payment))
            self.assertFalse(payment_domain_matches(policy,dict(payment,domain="live")))
            self.assertFalse(payment_domain_matches(policy,{"status":"success"}))
            with override_settings(PAYSTACK_SECRET_KEY="sk_test_other_integration_123456"):
                self.assertFalse(sandbox_policy_valid(policy))
                self.assertTrue(sandbox_policy_valid(policy,require_current_gateway=False))
            from apps.billing.event_plan_runtime import checkout_runtime_ready

            self.assertFalse(checkout_runtime_ready(
                project,policy,{"plan":"flex","workspace_projects":3},
            ))
            with (
                self.assertRaises(DatabaseError),transaction.atomic(),
            ):
                VersionedPaymentSandboxEvidence.objects.filter(pk=evidence.pk).update(amount_minor=5001)
