"""Actual same-DB versioned polling source/publisher/runtime/control proof."""

import hashlib
import json
import os
import subprocess
from unittest.mock import patch
from urllib.parse import quote, urlencode
from uuid import uuid4

from django.db import DatabaseError, connection, transaction
from psycopg import Error, connect
from psycopg.conninfo import make_conninfo

from apps.billing.event_plan_authority import revoke_event_plan_purchase
from apps.billing.event_plan_runtime import activate_paid_event_plan
from apps.controlplane.go_fleet_commission import commission_workspace
from apps.controlplane.go_versioned_polling_refresh import publish_versioned_workspace_polling
from apps.webhooks.models import APIKey, Endpoint, Project
from tests.test_versioned_auto_replay import ROOT, VersionedAutoReplayTests


class VersionedPollingPublicationTests(VersionedAutoReplayTests):
    test_actual_versioned_team_scheduled_recovery_one_id_no_new_debit = None

    def test_actual_versioned_polling_publication_and_historical_ack(self):
        # Reuse the exact isolated paid source/legacy history, TLS connection
        # and independent role fixture; our exercise replaces auto recovery.
        super().test_actual_versioned_team_scheduled_recovery_one_id_no_new_debit()

    def _exercise(self, worker, publisher, legacy, outbound, old, old_event, orphan):
        runtime = "versioned_polling_runtime_fixture"
        poll_publisher = "versioned_polling_publisher_fixture"
        control = "versioned_polling_control_fixture"
        roles = (runtime, poll_publisher, control)
        signatures = {
            runtime: (
                "polling_lease_runtime_ready(uuid)",
                "poll_runtime_lease_batch(bytea,uuid,uuid,uuid,integer,integer)",
                "poll_runtime_lease_ack(bytea,uuid,uuid,uuid,uuid,bigint)",
            ),
            poll_publisher: ("publish_versioned_polling_projection(uuid,text,uuid,bigint)",),
            control: (
                "polling_control_ready(uuid)",
                "polling_project_capability(uuid,uuid,uuid,uuid)",
                "polling_control_inventory(uuid,uuid)",
                "polling_control_create_group(uuid,uuid,text,integer)",
                "polling_control_delete_group(uuid,uuid,uuid,text)",
                "polling_control_list_credentials(uuid,uuid,uuid,uuid,integer)",
                "polling_control_issue(uuid,uuid,uuid,bytea,text,boolean,boolean,timestamptz)",
                "polling_control_rotate(uuid,uuid,uuid,uuid,bytea,text,timestamptz)",
                "polling_control_revoke(uuid,uuid,uuid,uuid)",
            ),
        }
        with connection.cursor() as cursor:
            cursor.execute((ROOT / "dataplane/versioned_polling_publication.sql").read_text())
            cursor.execute((ROOT / "dataplane/versioned_polling_group_scope.sql").read_text())
            for role, kind in zip(
                roles, ("polling_runtime", "polling_publisher", "polling_control"), strict=True
            ):
                cursor.execute(
                    f"CREATE ROLE {role} LOGIN NOINHERIT PASSWORD 'synthetic-poll-publication'"
                )
                cursor.execute(f"GRANT USAGE ON SCHEMA hookstride_data TO {role}")
                for signature in (
                    "versioned_billing_connection_identity()",
                    *signatures[role],
                ):
                    cursor.execute(
                        f"GRANT EXECUTE ON FUNCTION hookstride_data.{signature} TO {role}"
                    )
                cursor.execute(
                    """INSERT INTO hookstride_data.versioned_billing_role_commission
                        (kind,login_oid,target_id,runtime_manifest_digest,commissioning_until)
                       VALUES(%s,%s::regrole::oid,%s,%s,clock_timestamp()+interval '1 hour')""",
                    (kind, role, self.target, "b" * 64),
                )
            cursor.execute(
                "ALTER TABLE hookstride_data.destinations "
                "DROP CONSTRAINT go_destination_http_transport_only, "
                "ADD CONSTRAINT go_destination_transport_valid "
                "CHECK (transport IN ('http','polling'))"
            )
        try:
            self._exercise_polling(
                worker, publisher, legacy, outbound, old, runtime, poll_publisher, control
            )
        finally:
            with connection.cursor() as cursor:
                for role in roles:
                    cursor.execute(f"DROP OWNED BY {role}")
                    cursor.execute(f"DROP ROLE {role}")

    def _exercise_polling(
        self, worker, publisher, legacy, outbound, old, runtime, poll_publisher, control
    ):
        project = self.project
        project.refresh_from_db()
        if project.django_admission_epoch is None:
            project.django_admission_epoch = uuid4()
            project.save(update_fields=["django_admission_epoch"])
        with connection.cursor() as cursor:
            cursor.execute(
                "UPDATE hookstride_data.projects SET delivery_publisher_login=%s::regrole::oid "
                "WHERE id=%s",
                (publisher, project.pk),
            )
            cursor.execute(
                "SELECT hookstride_data.commission_delivery_claim_login(%s,%s::name,%s::name)",
                (project.pk, worker, legacy),
            )
            cursor.execute(
                "UPDATE hookstride_data.projects SET delivery_authority_handoff_epoch=%s,"
                "delivery_authority_allocation_id=%s,delivery_authority_grant_epoch=%s WHERE id=%s",
                (project.django_admission_epoch, old.pk, old.epoch, project.pk),
            )
            cursor.execute(
                "INSERT INTO hookstride_data.managed_inbound_authority(project_id,expires_at) "
                "VALUES(%s,clock_timestamp()+interval '5 minutes')",
                (project.pk,),
            )
        purchase = self.make_purchase("team", 250000)
        with patch("apps.billing.event_plan_runtime.activation_runtime_ready", return_value=True):
            purchase = activate_paid_event_plan(
                workspace_id=project.account_id, purchase_id=purchase.pk, target_id=self.target
            )
        endpoint = Endpoint.objects.create(
            project=project,
            name="Versioned polling fixture",
            url="",
            transport="polling",
            auto_replay_epoch=None,
            auto_replay_preference=False,
        )
        _, raw = APIKey.issue(project=project, name="Versioned polling acceptance")
        key = hashlib.sha256(raw.encode()).digest()
        cfg = connection.settings_dict
        owner = make_conninfo(
            host=cfg["HOST"],
            port=cfg["PORT"],
            dbname=cfg["NAME"],
            user=cfg["USER"],
            password=cfg["PASSWORD"],
            sslmode="disable",
        )
        ca = os.environ["HOOKSTRIDE_BILLING_ROUTER_TEST_CA"]

        def tls(login, password="synthetic-poll-publication"):
            query = urlencode({"sslmode": "verify-full", "sslrootcert": ca})
            return (
                f"postgresql://{quote(login, safe='')}:{password}@"
                f"{cfg['HOST']}:{cfg['PORT']}/{quote(cfg['NAME'], safe='')}?{query}"
            )

        with connect(owner, autocommit=True) as target:
            self.assertEqual(
                commission_workspace(
                    target,
                    workspace_id=project.account_id,
                    expected_target_id=self.target,
                    worker_login=worker,
                    legacy_login=legacy,
                    publisher_login=publisher,
                    delivery_key=b"d" * 32,
                    inbound_key=b"i" * 32,
                ),
                "draining",
            )

        def publish():
            with (
                connect(owner, autocommit=True) as target,
                connect(tls(poll_publisher), autocommit=True) as pub,
            ):
                return publish_versioned_workspace_polling(
                    target, pub, project.account_id, expected_target_id=self.target
                )

        self.assertEqual(publish(), 0)
        # An ordinary source/owner connection cannot forge independent runtime readiness.
        with self.assertRaises(DatabaseError), transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(
                """INSERT INTO hookstride_data.versioned_polling_runtime_evidence
                   VALUES(%s::regrole::oid,%s,%s,clock_timestamp()+interval '60 seconds')""",
                (runtime, self.target, "b" * 64),
            )
        binary = os.environ["HOOKSTRIDE_VERSIONED_OUTBOUND_TEST_BINARY"]

        def run(mode, consumer=None, event=None, secondary=False):
            result = subprocess.run(
                [binary, "-test.run", "^TestActualVersionedPollingPublication$", "-test.v"],
                env={
                    "PATH": os.defpath,
                    "RUNNER_ENVIRONMENT": "github-hosted",
                    "HOOKSTRIDE_VERSIONED_POLLING_DSN": tls(runtime),
                    "HOOKSTRIDE_VERSIONED_POLLING_TARGET": str(self.target),
                    "HOOKSTRIDE_VERSIONED_POLLING_MODE": mode,
                    "HOOKSTRIDE_VERSIONED_POLLING_PROJECT": str(project.pk),
                    "HOOKSTRIDE_VERSIONED_POLLING_DESTINATION": str(endpoint.pk),
                    "HOOKSTRIDE_VERSIONED_POLLING_CONSUMER": str(consumer),
                    "HOOKSTRIDE_VERSIONED_POLLING_EVENT": str(event),
                    "HOOKSTRIDE_VERSIONED_POLLING_SECONDARY": "1" if secondary else "0",
                },
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stdout[-3000:] + result.stderr[-1000:])
            self.assertIn("--- PASS: TestActualVersionedPollingPublication", result.stdout)

        run("heartbeat")
        with connection.cursor() as cursor:
            cursor.execute(
                f"GRANT SELECT ON hookstride_data.versioned_polling_runtime_evidence TO {legacy}"
            )
        try:
            self.assertEqual(publish(), 0)
        finally:
            with connection.cursor() as cursor:
                cursor.execute(
                    "REVOKE SELECT ON hookstride_data.versioned_polling_runtime_evidence "
                    f"FROM {legacy}"
                )
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT hookstride_data.versioned_polling_pins_private(),"
                "hookstride_data.versioned_delivery_configuration_fresh(%s,false),"
                "hookstride_data.versioned_polling_runtime_fresh(%s::regrole::oid,%s,%s),"
                "(SELECT count(*) FROM "
                "hookstride_data.versioned_polling_current_funding(%s,%s,%s))",
                (project.pk, runtime, self.target, "b" * 64, project.pk, self.target, "b" * 64),
            )
            self.assertEqual(cursor.fetchone(), (True, True, True, 1))
        self.assertEqual(publish(), 1)
        # Independent versioned worker evidence can disappear while the
        # older projection and meter receipt remain current. Full readiness
        # must reject that state rather than mark a workspace refreshed.
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT hookstride_data.assert_event_plan_polling(%s,%s,%s,%s,true)",
                (project.pk,endpoint.pk,self.target,"b"*64),
            )
            cursor.execute(
                "DELETE FROM hookstride_data.versioned_polling_runtime_evidence "
                "WHERE login_oid=%s::regrole::oid",(runtime,),
            )
        self.assertEqual(publish(),0)
        with self.assertRaises(DatabaseError),connection.cursor() as cursor:
            cursor.execute(
                "SELECT hookstride_data.assert_event_plan_polling(%s,%s,%s,%s,true)",
                (project.pk,endpoint.pk,self.target,"b"*64),
            )
        run("heartbeat")
        self.assertEqual(publish(),1)
        with connection.cursor() as cursor:
            cursor.execute(
                """SELECT q.group_limit,q.lease_epoch,c.id
                   FROM hookstride_data.event_plan_polling_projection q
                   JOIN hookstride_data.polling_consumers c ON c.project_id=q.project_id
                   WHERE q.project_id=%s AND c.destination_id=%s AND c.name='default'""",
                (project.pk, endpoint.pk),
            )
            cap, epoch, consumer = cursor.fetchone()
            self.assertEqual(cap, 10)
        self.assertEqual(publish(), 1)
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT lease_epoch FROM hookstride_data.event_plan_polling_projection "
                "WHERE project_id=%s",
                (project.pk,),
            )
            self.assertEqual(cursor.fetchone(), (epoch,))
        project.refresh_from_db()
        with connect(tls(control), autocommit=True) as ctl:
            self.assertEqual(
                ctl.execute(
                    "SELECT hookstride_data.polling_project_capability(%s,%s,%s,%s)",
                    (self.target, project.account_id, project.pk, project.django_admission_epoch),
                ).fetchone(),
                (10,),
            )
            self.assertEqual(
                ctl.execute(
                    "SELECT hookstride_data.polling_project_capability(%s,%s,%s,%s)",
                    (self.target, uuid4(), project.pk, project.django_admission_epoch),
                ).fetchone(),
                (0,),
            )
            ctl.execute(
                "SELECT hookstride_data.polling_control_issue(%s,%s,%s,%s,%s,true,true,"
                "clock_timestamp()+interval '1 hour')",
                (
                    project.pk,
                    endpoint.pk,
                    consumer,
                    hashlib.sha256(("whpc_" + "a" * 64).encode()).digest(),
                    "whpc_aaaaaaaa...aaaa",
                ),
            )
            for index in range(9):
                over_cap_group = ctl.execute(
                    "SELECT hookstride_data.polling_control_create_group(%s,%s,%s,10)",
                    (project.pk, endpoint.pk, f"fixture-{index}"),
                ).fetchone()[0]
            ctl.execute(
                "SELECT hookstride_data.polling_control_issue(%s,%s,%s,%s,%s,true,true,"
                "clock_timestamp()+interval '1 hour')",
                (
                    project.pk,
                    endpoint.pk,
                    over_cap_group,
                    hashlib.sha256(("whpc_" + "c" * 64).encode()).digest(),
                    "whpc_cccccccc...cccc",
                ),
            )
            with self.assertRaises(Error):
                ctl.execute(
                    "SELECT hookstride_data.polling_control_create_group(%s,%s,'over-cap',10)",
                    (project.pk, endpoint.pk),
                )

        def accepted(tag):
            with connect(tls(outbound, "synthetic-replay-worker"), autocommit=True) as out:
                out.execute(
                    "SELECT hookstride_data.versioned_billing_role_heartbeat('outbound',%s,%s)",
                    (self.target, "b" * 64),
                )
                result = out.execute(
                    "SELECT * FROM hookstride_data.event_plan_accept_outbound"
                    "(%s,%s,%s,%s,%s::jsonb,NULL::uuid,false)",
                    (
                        key,
                        str(endpoint.pk),
                        tag,
                        json.dumps(
                            [
                                {
                                    "endpoint": str(endpoint.pk),
                                    "event_type": "fixture.polling",
                                    "payload": 1,
                                }
                            ]
                        ),
                        json.dumps({str(endpoint.pk): "1"}),
                    ),
                ).fetchone()
                self.assertFalse(result[1])
                return result[0][0]["id"]

        first, second = accepted("poll-one"), accepted("poll-two")
        run("active", consumer, first)
        with transaction.atomic():
            revoke_event_plan_purchase(purchase.record)
        # A source project created just before the commercial stop still has
        # only an inert target shell. It must not block existing funded reads.
        inert = Project.objects.create(
            account_id=project.account_id, name="Pending race", slug="pending-race"
        )
        with connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO hookstride_data.projects(id,active,monthly_limit,config_expires_at) "
                "VALUES(%s,false,0,TIMESTAMPTZ '1970-01-01 00:00:00+00')",
                (inert.pk,),
            )
        with connect(owner, autocommit=True) as target:
            self.assertEqual(
                commission_workspace(
                    target,
                    workspace_id=project.account_id,
                    expected_target_id=self.target,
                    worker_login=worker,
                    legacy_login=legacy,
                    publisher_login=publisher,
                    delivery_key=b"d" * 32,
                    inbound_key=b"i" * 32,
                ),
                "draining",
            )
        inert.refresh_from_db()
        self.assertIsNone(inert.django_admission_epoch)
        run("heartbeat")
        self.assertEqual(publish(), 1)
        with connect(tls(control), autocommit=True) as ctl:
            self.assertEqual(
                ctl.execute(
                    "SELECT hookstride_data.polling_project_capability(%s,%s,%s,%s)",
                    (self.target, project.account_id, project.pk, project.django_admission_epoch),
                ).fetchone(),
                (0,),
            )
            with self.assertRaises(Error):
                ctl.execute(
                    "SELECT hookstride_data.polling_control_create_group(%s,%s,'stopped',10)",
                    (project.pk, endpoint.pk),
                )
        with self.assertRaises(Error):
            accepted("post-stop-no-funding")
        run("historical", consumer, second)
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT count(*),sum(units) FROM hookstride_data.event_plan_meter_receipts "
                "WHERE project_id=%s",
                (project.pk,),
            )
            self.assertEqual(cursor.fetchone(), (2, 2))
            cursor.execute(
                "SELECT acknowledged_position FROM hookstride_data.polling_consumers "
                "WHERE project_id=%s AND id=%s",
                (project.pk, consumer),
            )
            self.assertEqual(cursor.fetchone(), (2,))

        # Real paid downgrade: reconcile the exact revoked Team lot, then
        # confirm and activate a separate synthetic Flex purchase. Existing
        # 10 groups retain only their accepted Team positions beyond cap3.
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT lot_id FROM hookstride_data.event_plan_meter_lots WHERE purchase_id=%s",
                (purchase.pk,),
            )
            old_lot = cursor.fetchone()[0]
            cursor.execute(
                "SELECT hookstride_data.reconcile_event_plan_lot(%s,%s,%s)",
                (project.account_id, self.target, old_lot),
            )
            self.assertEqual(cursor.fetchone(), ("revoked",))
        Project.objects.filter(pk=inert.pk).update(is_active=False)
        flex = self.make_purchase("flex", 25000)
        with patch("apps.billing.event_plan_runtime.activation_runtime_ready", return_value=True):
            flex = activate_paid_event_plan(
                workspace_id=project.account_id, purchase_id=flex.pk, target_id=self.target
            )
        with connect(owner, autocommit=True) as target:
            self.assertEqual(
                commission_workspace(
                    target,
                    workspace_id=project.account_id,
                    expected_target_id=self.target,
                    worker_login=worker,
                    legacy_login=legacy,
                    publisher_login=publisher,
                    delivery_key=b"d" * 32,
                    inbound_key=b"i" * 32,
                ),
                "draining",
            )
        run("heartbeat")
        self.assertEqual(publish(), 1)
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT count(*) FILTER(WHERE read_through_position IS NULL),"
                "count(*) FILTER(WHERE read_through_position=2) "
                "FROM hookstride_data.versioned_polling_group_scope WHERE project_id=%s "
                "AND destination_id=%s",
                (project.pk, endpoint.pk),
            )
            self.assertEqual(cursor.fetchone(), (3, 7))
            cursor.execute(
                "SELECT lease_epoch FROM hookstride_data.event_plan_polling_projection "
                "WHERE project_id=%s",
                (project.pk,),
            )
            self.assertEqual(cursor.fetchone(), (epoch,))
        with connect(tls(control), autocommit=True) as ctl:
            inventory = ctl.execute(
                "SELECT hookstride_data.polling_control_inventory(%s,%s)",
                (project.pk, endpoint.pk),
            ).fetchone()[0]
            frozen = next(item for item in inventory["groups"] if item["id"] == str(over_cap_group))
            self.assertFalse(frozen["accepts_new_positions"])
            self.assertEqual(frozen["last_authorized_position"], "2")
            self.assertEqual(inventory["group_limit"], 3)
        third = accepted("poll-new-flex")
        run("historical", over_cap_group, first, secondary=True)
        run("historical", over_cap_group, second, secondary=True)
        run("empty", over_cap_group, secondary=True)
        run("active", consumer, third)
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT count(*),sum(units) FROM hookstride_data.event_plan_meter_receipts "
                "WHERE project_id=%s",
                (project.pk,),
            )
            self.assertEqual(cursor.fetchone(), (3, 3))
