"""Disposable-only fixture composed from pinned paid handoff pull requests."""

import hashlib
import os
from pathlib import Path
from uuid import uuid4

import psycopg
from django.db import connection
from django.test import override_settings
from psycopg import sql
from psycopg.conninfo import make_conninfo

from apps.billing.go_escrow import prepare_managed_inbound_project, provision
from apps.events.django_admission import (
    AdmissionFreezeConflict,
    DjangoAdmissionFrozen,
    freeze_django_admission,
)
from apps.webhooks.models import UsageMonthly
from apps.webhooks.usage import consume_event_quota
from tests.test_go_workspace_escrow import WorkspaceEscrowCase


class SimulatedInterruption(Exception):
    """Force a rollback after preparing the second database."""


@override_settings(GO_DELIVERY_PROJECT_ID="", GO_DASHBOARD_PROJECT_ID="")
class ComposedPaidHandoff(WorkspaceEscrowCase):
    def test_committed_freeze_and_pending_go_fail_closed_between_databases(self):
        from apps.controlplane.go_paid_pending_publisher import publish_inactive_paid_project_shells

        self.assertEqual(connection.vendor, "postgresql")
        self.assertNotEqual(connection.settings_dict["NAME"], "hookstride_data_plane_test")
        dsn = os.environ["HOOKSTRIDE_ESCROW_TEST_DATABASE_URL"]
        target = psycopg.connect(dsn)
        self.addCleanup(target.close)
        self.assertEqual(target.info.host, "127.0.0.1")
        self.assertEqual(target.info.dbname, "hookstride_data_plane_test")
        publisher_guard = Path("dataplane/paid_pending_publisher_draft.sql").read_text()
        worker_guard = Path("dataplane/delivery_claim_authority_draft.sql").read_text()
        with target.transaction():
            target.execute(publisher_guard)
            target.execute(worker_guard)

        allocation = self.reserve()
        scope = {"workspace_id": self.owner.pk, "allocation_id": allocation.pk}
        publish_inactive_paid_project_shells(target, **scope)
        provision(target, **scope)
        prepare_managed_inbound_project(target, **scope, project_id=self.project.pk)

        epoch = uuid4()
        old, ready = "old_" + uuid4().hex, "ready_" + uuid4().hex
        password = uuid4().hex
        key_hash = hashlib.sha256(uuid4().bytes).digest()
        endpoint = uuid4()
        with target.transaction():
            for name in (old, ready):
                role = sql.Identifier(name)
                target.execute(
                    sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                        role, sql.Literal(password),
                    ),
                )
                target.execute(sql.SQL("GRANT USAGE ON SCHEMA hookstride_data TO {}").format(role))
                target.execute(
                    sql.SQL("GRANT INSERT ON hookstride_data.delivery_outbox TO {}").format(role),
                )
            # Test callers get valid synthetic IDs and key material; production
            # publisher does not publish API keys or destinations at this stage.
            target.execute(
                "INSERT INTO hookstride_data.api_keys (digest, project_id) VALUES (%s,%s)",
                (key_hash, self.project.pk),
            )
            target.execute(
                "INSERT INTO hookstride_data.destinations (project_id,id) VALUES (%s,%s)",
                (self.project.pk, endpoint),
            )

        def assert_inactive_go(*, worker_proof):
            with target.transaction():
                self.assertEqual(target.execute(
                    """SELECT p.active, p.delivery_authority_handoff_epoch, g.consumed
                       FROM hookstride_data.projects p
                       JOIN hookstride_data.workspace_intake_grant_projects gp ON gp.project_id=p.id
                       JOIN hookstride_data.workspace_intake_grants g
                           ON g.allocation_id=gp.allocation_id
                       WHERE p.id=%s AND g.allocation_id=%s""",
                    (self.project.pk, allocation.pk),
                ).fetchone(), (False, worker_proof, 0))
            receipt = uuid4().hex
            receipt_digest = hashlib.sha256(receipt.encode()).digest()
            try:
                with target.transaction():
                    result = target.execute(
                        """SELECT accepted_event FROM hookstride_data.accept_single_event(
                            %s,%s::text,%s,%s,'fixture.handoff','{}'::jsonb
                        )""",
                        (key_hash, str(endpoint), receipt, receipt_digest),
                    ).fetchone()
                    self.assertTrue(result is None or result[0] is None)
            except psycopg.DatabaseError as exc:
                state = exc.sqlstate or ""
                # Expected business/auth refusal only; missing schema or other
                # PostgreSQL errors are failures, not evidence of a safe fence.
                self.assertTrue(
                    state.startswith("HS") or state == "28000",
                    f"Unexpected Go admission SQL state: {exc.sqlstate}",
                )
            with target.transaction():
                self.assertEqual(target.execute(
                    "SELECT count(*) FROM hookstride_data.events WHERE project_id=%s",
                    (self.project.pk,),
                ).fetchone()[0], 0)

        def bind_worker(grant_epoch):
            target.execute(
                """SELECT hookstride_data.prepare_paid_delivery_claim_login(
                   %s::uuid,%s::name,%s::name,%s::uuid,%s::uuid,%s::bigint,%s::uuid)""",
                (self.project.pk, ready, old, self.owner.pk, allocation.pk, grant_epoch, epoch),
            )

        with self.assertRaises(AdmissionFreezeConflict):
            freeze_django_admission(
                workspace_id=self.foreign.account_id, project_id=self.project.pk, epoch=epoch,
            )
        self.assertEqual(consume_event_quota(self.project).events_ingested, 1)
        assert_inactive_go(worker_proof=None)

        freeze_django_admission(
            workspace_id=self.owner.pk, project_id=self.project.pk, epoch=epoch,
        )
        with self.assertRaises(psycopg.errors.CheckViolation), target.transaction():
            bind_worker(allocation.epoch + 1)
        with self.assertRaises(SimulatedInterruption), target.transaction():
            bind_worker(allocation.epoch)
            raise SimulatedInterruption
        with self.assertRaises(DjangoAdmissionFrozen):
            consume_event_quota(self.project)
        self.project.refresh_from_db()
        self.assertEqual(self.project.django_admission_epoch, epoch)
        assert_inactive_go(worker_proof=None)

        with target.transaction():
            bind_worker(allocation.epoch)
        assert_inactive_go(worker_proof=epoch)
        for name in (old, ready):
            with psycopg.connect(make_conninfo(dsn, user=name, password=password)) as worker:
                with (
                    self.assertRaises(psycopg.errors.InsufficientPrivilege) as denied,
                    worker.transaction(),
                ):
                    worker.execute(
                        """INSERT INTO hookstride_data.delivery_outbox
                             (event_id,scope_project,lease_token)
                           VALUES (gen_random_uuid(),%s,gen_random_uuid())""",
                        (self.project.pk,),
                    )
                self.assertEqual(
                    denied.exception.diag.message_primary,
                    "Prepared delivery authority is dormant",
                )
        with self.assertRaises(psycopg.errors.CheckViolation), target.transaction():
            target.execute(
                "UPDATE hookstride_data.projects SET active=true WHERE id=%s", (self.project.pk,),
            )
        self.assertEqual(consume_event_quota(self.sibling).events_ingested, 1)
        self.assertEqual(UsageMonthly.objects.get(project=self.project).events_ingested, 1)
