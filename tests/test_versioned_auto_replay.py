"""Real TLS restricted publisher, funded worker and same-ID no-debit recovery."""

import hashlib
import json
import os
import subprocess
from datetime import timedelta
from pathlib import Path
from time import sleep
from unittest.mock import patch
from urllib.parse import quote, urlencode
from uuid import uuid4

from django.db import DatabaseError, connection, transaction
from django.utils import timezone
from psycopg import Error, connect
from psycopg.conninfo import make_conninfo

from apps.billing.event_plan_authority import revoke_event_plan_purchase
from apps.billing.event_plan_runtime import activate_paid_event_plan
from apps.billing.go_escrow import _settle
from apps.billing.models import WorkspaceGoAllocation
from apps.controlplane.go_fleet_commission import commission_workspace
from apps.controlplane.go_project_sync import (
    read_locked_configuration,
)
from apps.controlplane.go_versioned_replay_refresh import (
    publish_versioned_workspace_replay,
)
from apps.destinations.auto_replay import runtime_replay_receipt
from apps.webhooks.models import APIKey, Endpoint
from tests.test_event_plan_meter_foundation import ROOT, EventPlanMeterFoundationTests


class VersionedAutoReplayTests(EventPlanMeterFoundationTests):
    def test_actual_versioned_team_scheduled_recovery_one_id_no_new_debit(self):
        worker = "versioned_replay_worker_fixture"
        publisher = "versioned_replay_publisher_fixture"
        legacy = "versioned_replay_legacy_fixture"
        outbound = "event_plan_outbound_fixture"
        base = "versioned_replay_base_fixture"
        roles = (worker, publisher, legacy, outbound, base)
        old, old_event, orphan = self._legacy_receipt_fixture()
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
                "versioned_billing_connection_identity.sql",
                "versioned_delivery_project_commission.sql",
            ):
                cursor.execute((ROOT / "dataplane" / filename).read_text())
            for filename in (
                "scheduled_replay_reservation",
                "scheduled_replay_publication",
                "scheduled_replay_due",
                "lease_replay_recovery",
                "lease_replay_publication",
            ):
                sql = (ROOT / "dataplane/experimental" / f"{filename}.sql").read_text()
                cursor.execute(
                    "\n".join(
                        line
                        for line in sql.splitlines()
                        if line.strip() not in {"BEGIN;", "COMMIT;"}
                    )
                )
            cursor.execute(
                (ROOT / "dataplane/versioned_auto_replay_authority.sql").read_text()
            )
            for login in roles:
                cursor.execute(
                    f"CREATE ROLE {login} LOGIN NOINHERIT PASSWORD 'synthetic-replay-worker'"
                )
                cursor.execute(f"GRANT USAGE ON SCHEMA hookstride_data TO {login}")
            for login in (worker, legacy):
                cursor.execute(
                    "GRANT SELECT ON hookstride_data.projects,hookstride_data.destinations,"
                    "hookstride_data.destination_delivery,hookstride_data.delivery_outbox,"
                    f"hookstride_data.events TO {login}"
                )
                cursor.execute(
                    "GRANT UPDATE(lease_token,available_at,completed_attempts,"
                    "payload_contract_snapshot)"
                    f" ON hookstride_data.delivery_outbox TO {login}"
                )
                cursor.execute(
                    f"GRANT DELETE ON hookstride_data.delivery_outbox TO {login}"
                )
                cursor.execute(
                    f"GRANT INSERT ON hookstride_data.delivery_attempts TO {login}"
                )
                cursor.execute(
                    f"GRANT UPDATE(status) ON hookstride_data.events TO {login}"
                )
            cursor.execute(
                "INSERT INTO hookstride_data.compatible_delivery_logins VALUES(%s::regrole::oid)",
                (worker,),
            )
            cursor.execute(
                "GRANT EXECUTE ON FUNCTION hookstride_data.prune_commissioned_history(uuid) "
                f"TO {worker}"
            )
            for login in (worker, publisher, outbound, base):
                cursor.execute(
                    "GRANT EXECUTE ON FUNCTION hookstride_data."
                    "versioned_billing_connection_identity() "
                    f"TO {login}"
                )
            for signature in (
                "refresh_versioned_replay_worker()",
                "reserve_scheduled_replay(uuid,uuid)",
                "advance_lease_replay(uuid,uuid,integer)",
                "due_scheduled_replay_destinations(uuid,integer)",
                "staging_replay_dispatch_allowed(uuid,uuid)",
            ):
                cursor.execute(
                    f"GRANT EXECUTE ON FUNCTION hookstride_data.{signature} TO {worker}"
                )
            for signature in (
                "publish_scheduled_replay(uuid,bigint,jsonb)",
                "publish_recovery_replay(uuid,bigint,jsonb)",
            ):
                cursor.execute(
                    f"GRANT EXECUTE ON FUNCTION hookstride_data.{signature} TO {publisher}"
                )
            for signature in (
                "event_plan_accept_outbound(bytea,text,text,text,jsonb,uuid,boolean)",
                "versioned_billing_role_heartbeat(text,uuid,text)",
            ):
                cursor.execute(
                    f"GRANT EXECUTE ON FUNCTION hookstride_data.{signature} TO {outbound}"
                )
            cursor.execute(
                """INSERT INTO hookstride_data.versioned_billing_connection_pin
                    (singleton,base_login_oid,target_id,runtime_manifest_digest,database_oid,
                    system_identifier_sha256,server_address,server_port,commissioning_until)
                   SELECT true,%s::regrole::oid,%s,%s,d.oid,
                      encode(sha256(convert_to(c.system_identifier::text,'UTF8')),'hex'),
                      inet_server_addr(),inet_server_port(),clock_timestamp()+interval '1 hour'
                   FROM pg_database d CROSS JOIN pg_control_system() c
                   WHERE d.datname=current_database()""",
                (base, self.target, "b" * 64),
            )
            for kind, login in (
                ("replay_worker", worker),
                ("replay_publisher", publisher),
                ("outbound", outbound),
            ):
                cursor.execute(
                    """INSERT INTO hookstride_data.versioned_billing_role_commission
                        (kind,login_oid,target_id,runtime_manifest_digest,commissioning_until)
                       VALUES(%s,%s::regrole::oid,%s,%s,clock_timestamp()+interval '1 hour')""",
                    (kind, login, self.target, "b" * 64),
                )
            cursor.execute(
                """INSERT INTO hookstride_data.event_plan_outbound_runtime
                   VALUES(true,%s::regrole::oid,%s,%s,clock_timestamp()-interval '1 second')""",
                (outbound, self.target, "b" * 64),
            )
        try:
            self._exercise(worker, publisher, legacy, outbound, old, old_event, orphan)
        finally:
            with connection.cursor() as cursor:
                for login in roles:
                    cursor.execute(f"DROP OWNED BY {login}")
                    cursor.execute(f"DROP ROLE {login}")

    def _legacy_receipt_fixture(self):
        project = self.project
        now = timezone.now()
        old = WorkspaceGoAllocation.objects.create(
            workspace_id=project.account_id,
            target_id=self.target,
            epoch=1,
            month=now.date().replace(day=1),
            source=WorkspaceGoAllocation.Source.FREE,
            expires_at=now + timedelta(minutes=5),
            units=1,
            project_ids=[str(project.pk)],
        )
        endpoint = Endpoint.objects.create(
            project=project,
            name="Retained legacy fixture",
            url="https://example.com/legacy-recovery",
            auto_replay_preference=False,
        )
        actual, orphan = uuid4(), uuid4()
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO hookstride_data.workspace_intake_grants "
                "(workspace_id,month,allocated,expires_at,allocation_id,allocation_epoch) "
                "VALUES(%s,%s,1,%s,%s,1)",
                (project.account_id, old.month, old.expires_at, old.pk),
            )
            cursor.execute(
                "INSERT INTO hookstride_data.workspace_intake_grant_projects "
                "VALUES(%s,%s)",
                (old.pk, project.pk),
            )
            cursor.execute(
                "INSERT INTO hookstride_data.destinations(project_id,id) VALUES(%s,%s)",
                (project.pk, endpoint.pk),
            )
            cursor.execute(
                "INSERT INTO hookstride_data.monthly_usage(project_id,month,accepted) "
                "VALUES(%s,%s,1)",
                (project.pk, old.month),
            )
            cursor.execute(
                "INSERT INTO hookstride_data.events "
                "(id,project_id,destination_id,event_type,payload,status,idempotency_key) "
                "VALUES(%s,%s,%s,'legacy.fixture','1','failed','legacy-exact')",
                (actual, project.pk, endpoint.pk),
            )
            cursor.execute(
                "INSERT INTO hookstride_data.acceptance_receipts "
                "(project_id,scope,idempotency_key,fingerprint,result) VALUES"
                "(%s,%s,'legacy-exact',%s,%s::jsonb)",
                (
                    project.pk,
                    str(endpoint.pk),
                    hashlib.sha256(b"legacy-fixture").digest(),
                    json.dumps(
                        [
                            {
                                "id": str(actual),
                                "endpoint": str(endpoint.pk),
                                "event_type": "legacy.fixture",
                                "status": "pending",
                            }
                        ]
                    ),
                ),
            )
            cursor.execute(
                "UPDATE hookstride_data.workspace_intake_grants SET sealed_at=clock_timestamp() "
                "WHERE allocation_id=%s RETURNING sealed_at",
                (old.pk,),
            )
            sealed = cursor.fetchone()[0]
        _settle(project.account_id, old.pk, 1, {str(project.pk): 1}, observed_at=sealed)
        with connection.cursor() as cursor:
            # Independently committed old orphan, same project and aggregate
            # usage but no event-level acceptance receipt.
            cursor.execute(
                "INSERT INTO hookstride_data.events "
                "(id,project_id,destination_id,event_type,payload,status,idempotency_key) "
                "VALUES(%s,%s,%s,'legacy.fixture','1','failed','legacy-orphan')",
                (orphan, project.pk, endpoint.pk),
            )
        return old, actual, orphan

    def _exercise(self, worker, publisher, legacy, outbound, old, old_event, orphan):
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
                "delivery_authority_allocation_id=%s,delivery_authority_grant_epoch=%s "
                "WHERE id=%s",
                (project.django_admission_epoch, old.pk, old.epoch, project.pk),
            )
            cursor.execute(
                "INSERT INTO hookstride_data.managed_inbound_authority(project_id,expires_at) "
                "VALUES(%s,clock_timestamp()+interval '5 minutes')",
                (project.pk,),
            )
        purchase = self.make_purchase("team", 250000)
        with patch(
            "apps.billing.event_plan_runtime.activation_runtime_ready",
            return_value=True,
        ):
            purchase = activate_paid_event_plan(
                workspace_id=project.account_id,
                purchase_id=purchase.pk,
                target_id=self.target,
            )
        endpoint = Endpoint.objects.create(
            project=project,
            name="Synthetic schedule",
            url="https://example.com/recovery",
            auto_replay_preference=True,
            auto_replay_trigger=Endpoint.AutoReplayTrigger.SCHEDULED_SWEEPS,
            auto_replay_max_replays=10,
        )
        _, raw = APIKey.issue(project=project, name="Recovery worker accepted event")
        digest = hashlib.sha256(raw.encode()).digest()
        cfg = connection.settings_dict
        owner = make_conninfo(
            host=cfg["HOST"],
            port=cfg["PORT"],
            dbname=cfg["NAME"],
            user=cfg["USER"],
            password=cfg["PASSWORD"],
            sslmode="disable",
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
                "refreshed",
            )
        with transaction.atomic(), connection.cursor() as cursor:
            config = read_locked_configuration(
                project.pk, b"d" * 32, None, fleet=True, versioned_plan="team"
            )
            self.assertIsNone(config.disabled_reason)
            self.assertIn(endpoint.pk, config.delivery_replay_policies)
            cursor.execute(
                "SELECT hookstride_data.versioned_replay_event_funded(%s,%s),"
                "hookstride_data.versioned_replay_event_funded(%s,%s)",
                (project.pk, old_event, project.pk, orphan),
            )
            self.assertEqual(cursor.fetchone(), (True, False))
        ca = os.environ["HOOKSTRIDE_BILLING_ROUTER_TEST_CA"]
        self.assertTrue(Path(ca).is_file())

        def tls(login):
            query = urlencode({"sslmode": "verify-full", "sslrootcert": ca})
            return (
                f"postgresql://{quote(login, safe='')}:synthetic-replay-worker@"
                f"{cfg['HOST']}:{cfg['PORT']}/{quote(cfg['NAME'], safe='')}?{query}"
            )

        worker_dsn = tls(worker)
        binary = os.environ["HOOKSTRIDE_VERSIONED_OUTBOUND_TEST_BINARY"]
        self.assertTrue(Path(binary).is_file())

        def run(mode):
            result = subprocess.run(
                [binary, "-test.run", "^TestActualVersionedRecoveryWorker$", "-test.v"],
                env={
                    "PATH": os.defpath,
                    "RUNNER_ENVIRONMENT": "github-hosted",
                    "HOOKSTRIDE_VERSIONED_REPLAY_WORKER_DSN": worker_dsn,
                    "HOOKSTRIDE_VERSIONED_REPLAY_PROJECT": str(project.pk),
                    "HOOKSTRIDE_VERSIONED_REPLAY_DESTINATION": str(endpoint.pk),
                    "HOOKSTRIDE_VERSIONED_REPLAY_WORKER_MODE": mode,
                    "HOOKSTRIDE_VERSIONED_REPLAY_POLICY": config.delivery_replay_policies[
                        endpoint.pk
                    ].hex(),
                },
                capture_output=True,
                text=True,
                timeout=35,
                check=False,
            )
            self.assertEqual(
                result.returncode, 0, result.stdout[-3000:] + result.stderr[-1000:]
            )

        with (
            connect(owner, autocommit=True) as target,
            connect(tls(publisher), autocommit=True) as pub,
        ):
            self.assertEqual(
                publish_versioned_workspace_replay(
                    target,
                    pub,
                    project.account_id,
                    b"d" * 32,
                    expected_target_id=self.target,
                ),
                0,
            )
            run("heartbeat")
            self.assertEqual(
                publish_versioned_workspace_replay(
                    target,
                    pub,
                    project.account_id,
                    b"d" * 32,
                    expected_target_id=self.target,
                ),
                1,
            )
            self.assertIsNotNone(runtime_replay_receipt(project, "team"))
            with self.assertRaises(Error):
                pub.execute(
                    "SELECT hookstride_data.publish_scheduled_replay(%s,1,%s::jsonb)",
                    (
                        project.pk,
                        json.dumps(
                            [
                                {
                                    "destination_id": str(endpoint.pk),
                                    "policy": config.delivery_replay_policies[
                                        endpoint.pk
                                    ].hex(),
                                    "cap": 11,
                                }
                            ]
                        ),
                    ),
                )
        with (
            self.assertRaises(DatabaseError),
            transaction.atomic(),
            connection.cursor() as cursor,
        ):
            cursor.execute(
                "UPDATE hookstride_data.versioned_replay_worker_receipt "
                "SET expires_at=clock_timestamp()+interval '90 seconds'"
            )

        def accepted(tag):
            with connect(tls(outbound), autocommit=True) as out:
                out.execute(
                    "SELECT hookstride_data.versioned_billing_role_heartbeat('outbound',%s,%s)",
                    (self.target, "b" * 64),
                )
                result = out.execute(
                    "SELECT * FROM hookstride_data.event_plan_accept_outbound"
                    "(%s,%s,%s,%s,%s::jsonb,NULL::uuid,false)",
                    (
                        digest,
                        str(endpoint.pk),
                        tag,
                        json.dumps(
                            [
                                {
                                    "endpoint": str(endpoint.pk),
                                    "event_type": "fixture.recovery",
                                    "payload": 1,
                                }
                            ]
                        ),
                        json.dumps({str(endpoint.pk): "1"}),
                    ),
                ).fetchone()
                self.assertFalse(result[1])
                identifier = result[0][0]["id"]
            with connection.cursor() as cursor:
                cursor.execute(
                    "UPDATE hookstride_data.delivery_outbox SET completed_attempts=5 "
                    "WHERE event_id=%s",
                    (identifier,),
                )
            return identifier

        def schedule(identifier):
            run("fail")
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT status,recovery_due_at>clock_timestamp() "
                    "FROM hookstride_data.events WHERE id=%s",
                    (identifier,),
                )
                self.assertEqual(cursor.fetchone(), ("failed", True))
            sleep(10.2)
            with connect(worker_dsn, autocommit=True) as db:
                db.execute("SELECT set_config('hookstride.delivery_epoch','1',false)")
                due = db.execute(
                    "SELECT * FROM hookstride_data.due_scheduled_replay_destinations(%s,8)",
                    (project.pk,),
                ).fetchall()
                self.assertIn((endpoint.pk,), due)
                self.assertEqual(
                    db.execute(
                        "SELECT hookstride_data.reserve_scheduled_replay(%s,%s)",
                        (project.pk, endpoint.pk),
                    ).fetchone(),
                    (True,),
                )

        first = accepted("actual-recovery-one")
        schedule(first)
        run("recover")
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT status,recovery_replay_count FROM hookstride_data.events WHERE id=%s",
                (first,),
            )
            self.assertEqual(cursor.fetchone(), ("delivered", 1))
            cursor.execute(
                "SELECT count(*),sum(units) FROM hookstride_data.event_plan_meter_receipts "
                "WHERE project_id=%s",
                (project.pk,),
            )
            self.assertEqual(cursor.fetchone(), (1, 1))
        second = accepted("actual-recovery-two")
        schedule(second)
        with transaction.atomic():
            revoke_event_plan_purchase(purchase.record)
        self.assertIsNone(runtime_replay_receipt(project, "team"))
        run("stopped")
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT count(*),sum(units) FROM hookstride_data.event_plan_meter_receipts "
                "WHERE project_id=%s",
                (project.pk,),
            )
            self.assertEqual(cursor.fetchone(), (2, 2))
            cursor.execute(
                "SELECT count(*) FROM hookstride_data.events WHERE project_id=%s",
                (project.pk,),
            )
            self.assertEqual(cursor.fetchone()[0], 4)
