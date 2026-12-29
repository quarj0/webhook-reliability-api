"""Synthetic same-database Team authority for the restricted dashboard v3 test only."""

import os
from datetime import UTC, timedelta
from uuid import UUID

from django.db import connection
from django.utils import timezone

from apps.billing.models import WorkspaceGoAllocation
from apps.controlplane.models import ProjectSubscription, ProjectSubscriptionSecurityEpoch
from apps.webhooks.models import Account, Project


def run():
    assert os.environ["RUNNER_ENVIRONMENT"] == "github-hosted"
    assert connection.settings_dict["HOST"] == "127.0.0.1"
    assert connection.settings_dict["NAME"] == "hookstride_production_fixture"
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_database(),session_user")
        assert cursor.fetchone() == ("hookstride_production_fixture", "ci")
        cursor.execute("SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton")
        target = cursor.fetchone()[0]
    assert not Account.objects.exists() and not Project.objects.exists()
    now = timezone.now()
    workspace = Account.objects.create(
        id=UUID("44000000-0000-4000-8000-000000000001"), name="Fixture", slug="dashboard-v3",
    )
    project = Project.objects.create(
        id=UUID("11000000-0000-4000-8000-000000000001"),
        account=workspace, name="Fixture", slug="scope",
        django_admission_epoch=UUID("66000000-0000-4000-8000-000000000001"),
    )
    subscription = ProjectSubscription.objects.create(
        id=UUID("88000000-0000-4000-8000-000000000001"), project=project,
        provider="direct", plan_code="team", status="active",
        current_period_end=now + timedelta(days=1),
    )
    assert ProjectSubscriptionSecurityEpoch.objects.filter(subscription=subscription).exists()
    allocation = WorkspaceGoAllocation.objects.create(
        id=UUID("55000000-0000-4000-8000-000000000001"),
        workspace=workspace, subscription=subscription, source="team", epoch=1,
        target_id=target, month=now.astimezone(UTC).date().replace(day=1),
        period_start=now, expires_at=now+timedelta(days=1), units=1000,
        project_ids=[str(project.pk)],
    )
    with connection.cursor() as cursor:
        cursor.execute(
            "INSERT INTO hookstride_data.workspace_intake_projects(project_id,workspace_id) "
            "VALUES (%s,%s)", [project.pk, workspace.pk],
        )
        cursor.execute("""
            INSERT INTO hookstride_data.workspace_intake_grants
             (workspace_id,month,allocated,expires_at,allocation_id,allocation_epoch)
            VALUES (%s,%s,%s,%s,%s,%s)
        """, [workspace.pk, allocation.month, allocation.units, allocation.expires_at,
              allocation.pk, allocation.epoch])
        cursor.execute(
            "INSERT INTO hookstride_data.workspace_intake_grant_projects(allocation_id,project_id) "
            "VALUES (%s,%s)", [allocation.pk, project.pk],
        )
        cursor.execute("""
            UPDATE hookstride_data.projects SET
              delivery_authority_login='hookstride_prod_go_worker'::regrole::oid,
              delivery_publisher_login='hookstride_prod_go_publisher'::regrole::oid,
              delivery_authority_epoch=1,delivery_authority_allocation_id=%s,
              delivery_authority_grant_epoch=1,delivery_authority_handoff_epoch=%s,
              log_retention_days=90
            WHERE id=%s
        """, [allocation.pk, project.django_admission_epoch, project.pk])
        assert cursor.rowcount == 1


run()
