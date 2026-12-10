"""Compose the real Django and Go Shopify handoff primitives in disposable SQL only."""

import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest import skipUnless
from uuid import uuid4

import psycopg
from django.db import connection
from django.test import TransactionTestCase
from django.utils import timezone

from apps.billing.go_escrow import prepare_managed_inbound_project, provision, reserve
from apps.controlplane.go_paid_pending_publisher import publish_inactive_paid_project_shells
from apps.controlplane.go_shopify_handoff_evidence import (
    HandoffEvidence,
    observe_dormant_shopify_handoff,
)
from apps.controlplane.models import ProjectSubscription
from apps.events.django_admission import freeze_django_admission
from apps.webhooks.models import Account, Project

_GO_FILE_DIR = Path(__file__).resolve().parents[1] / "dataplane"
_TARGET_VAR = "HOOKSTRIDE_ESCROW_TEST_DATABASE_URL"


@skipUnless(os.environ.get(_TARGET_VAR), "Requires disposable PostgreSQL databases")
class DormantShopifyPostgresTests(TransactionTestCase):
    def test_observer_composes_real_fences_without_enabling_intake(self):
        self.assertEqual(connection.vendor, "postgresql")
        self.assertEqual(connection.settings_dict["HOST"], "127.0.0.1")
        self.assertEqual(connection.settings_dict["NAME"], "test_hookstride_django_fixture")
        target_dsn = os.environ[_TARGET_VAR]
        target_params = psycopg.conninfo.conninfo_to_dict(target_dsn)
        self.assertEqual(target_params["host"], "127.0.0.1")
        self.assertEqual(target_params["dbname"], "hookstride_data_plane_test")
        with psycopg.connect(target_dsn, autocommit=True) as target:
            self.assertEqual(target.info.dbname, "hookstride_data_plane_test")
            self.assertEqual(target.info.host, "127.0.0.1")
            with target.transaction():
                for name in (
                    "paid_pending_publisher_draft.sql",
                    "delivery_claim_authority_draft.sql",
                ):
                    target.execute((_GO_FILE_DIR / name).read_text())
                target.execute("CREATE ROLE shopify_fixture_compatible LOGIN")
                target.execute("CREATE ROLE shopify_fixture_legacy LOGIN")

            owner = Account.objects.create(name="Shopify fixture", slug="shopify-fixture")
            foreign = Account.objects.create(name="Foreign", slug="shopify-foreign")
            primary = Project.objects.create(account=owner, name="Primary", slug="primary")
            sibling = Project.objects.create(account=owner, name="Sibling", slug="sibling")
            subscription = ProjectSubscription.objects.create(
                project=primary, provider="direct", plan_code="flex", metadata={"flex_credits": 10},
            )
            now = timezone.now().astimezone(UTC)
            next_month = (now.replace(day=28) + timedelta(days=4)).date().replace(day=1)
            expires_at = min(now + timedelta(hours=1), datetime.combine(
                next_month, datetime.min.time(), UTC,
            ))
            workspace = owner.pk
            project = primary.pk
            allocation = reserve(
                workspace_id=workspace, allocation_id=uuid4(), subscription_id=subscription.pk,
                units=7, expires_at=expires_at,
            )
            handoff = uuid4()
            scope = {
                "workspace_id": workspace,
                "allocation_id": allocation.pk,
                "project_id": project,
                "handoff_epoch": handoff,
                "compatible_worker": "shopify_fixture_compatible",
            }
            dormant = {"workspace_id": workspace, "allocation_id": allocation.pk}
            publish_inactive_paid_project_shells(target, **dormant)
            provision(target, **dormant)
            prepare_managed_inbound_project(target, project_id=project, **dormant)
            target.execute(
                "SELECT hookstride_data.prepare_paid_delivery_claim_login("
                "%s, %s, %s, %s, %s, %s, %s)",
                (project, scope["compatible_worker"], "shopify_fixture_legacy",
                 workspace, allocation.pk, allocation.epoch, handoff),
            )
            self.assertEqual(
                observe_dormant_shopify_handoff(target, **scope), HandoffEvidence(False, False),
            )
            freeze_django_admission(workspace_id=workspace, project_id=project, epoch=handoff)
            self.assertEqual(
                observe_dormant_shopify_handoff(target, **scope), HandoffEvidence(True, True),
            )

            for key, wrong in (
                ("project_id", sibling.pk),
                ("workspace_id", foreign.pk),
                ("allocation_id", uuid4()),
                ("handoff_epoch", uuid4()),
                ("compatible_worker", "shopify_fixture_legacy"),
            ):
                with self.subTest(field=key):
                    self.assertFalse(observe_dormant_shopify_handoff(
                        target, **(scope | {key: wrong}),
                    ).dormant_go_authority_observed)

            for table, trigger in (
                ("webhooks_usagemonthly", "hookstride_django_admission_guard"),
                ("webhooks_event", "hookstride_django_event_admission_guard"),
            ):
                with self.subTest(trigger=trigger), connection.cursor() as cursor:
                    # Both identifiers are constants, and only the disposable DB is reachable.
                    cursor.execute(f"ALTER TABLE {table} DISABLE TRIGGER {trigger}")
                    try:
                        self.assertEqual(
                            observe_dormant_shopify_handoff(target, **scope),
                            HandoffEvidence(False, False),
                        )
                    finally:
                        cursor.execute(f"ALTER TABLE {table} ENABLE TRIGGER {trigger}")

            target.execute(
                "ALTER TABLE hookstride_data.delivery_outbox "
                "DISABLE TRIGGER outbox_delivery_claim_login",
            )
            try:
                self.assertEqual(
                    observe_dormant_shopify_handoff(target, **scope),
                    HandoffEvidence(True, False),
                )
            finally:
                target.execute(
                    "ALTER TABLE hookstride_data.delivery_outbox "
                    "ENABLE TRIGGER outbox_delivery_claim_login",
                )
            self.assertEqual(target.execute(
                "SELECT active, config_generation, monthly_limit "
                "FROM hookstride_data.projects WHERE id = %s",
                (project,),
            ).fetchone(), (False, 0, 0))
            self.assertEqual(target.execute(
                "SELECT consumed FROM hookstride_data.workspace_intake_grants "
                "WHERE allocation_id = %s",
                (allocation.pk,),
            ).fetchone(), (0,))
