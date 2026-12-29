"""Synthetic legacy Free/Flex/Team authority for the restricted v3 fixture only."""

import os
from datetime import UTC, timedelta
from uuid import UUID

from django.db import connection
from django.utils import timezone

from apps.billing.models import WorkspaceGoAllocation
from apps.controlplane.models import ProjectSubscription, ProjectSubscriptionSecurityEpoch
from apps.webhooks.models import Account, Project


def identity(prefix, suffix):
    return UUID(f"{prefix}000000-0000-4000-8000-{suffix:012d}")


def seed_authority(target, suffix, plan, used):
    now = timezone.now()
    workspace = Account.objects.create(
        id=identity("44", suffix), name="Fixture", slug=f"dashboard-v3-{suffix}",
    )
    project = Project.objects.create(
        id=identity("11", suffix), account=workspace, name="Fixture", slug="scope",
        django_admission_epoch=identity("66", suffix),
    )
    subscription = None
    if plan != "free":
        subscription = ProjectSubscription.objects.create(
            id=identity("88", suffix), project=project,
            provider="direct", plan_code=plan, status="active",
            current_period_end=now + timedelta(days=1),
        )
        assert ProjectSubscriptionSecurityEpoch.objects.filter(subscription=subscription).exists()
    allocation = WorkspaceGoAllocation.objects.create(
        id=identity("55", suffix), workspace=workspace, subscription=subscription,
        source=plan, epoch=1, target_id=target,
        month=now.astimezone(UTC).date().replace(day=1),
        period_start=now, expires_at=now+timedelta(days=1), units=1000,
        project_ids=[str(project.pk)],
    )
    with connection.cursor() as cursor:
        if suffix in (6, 7):
            cursor.execute("""
                INSERT INTO hookstride_data.projects(id,active,config_expires_at,environment)
                VALUES (%s,true,statement_timestamp()+interval '1 day','production')
            """, [project.pk])
        if suffix in (6, 7):
            cursor.execute("""
                INSERT INTO hookstride_data.dashboard_read_keys(project_id,digest)
                VALUES (%s,%s)
            """, [project.pk, bytes([suffix*17])*32])
        # This fixture seeds the independent committed target counter before
        # binding the workspace grant, just as the older bootstrap fixture.
        cursor.execute("""
            INSERT INTO hookstride_data.monthly_usage(project_id,month,accepted)
            VALUES (%s,%s,%s)
        """, [project.pk, allocation.month, used])
        cursor.execute(
            "INSERT INTO hookstride_data.workspace_intake_projects(project_id,workspace_id) "
            "VALUES (%s,%s)", [project.pk, workspace.pk],
        )
        cursor.execute("""
            INSERT INTO hookstride_data.workspace_intake_grants
             (workspace_id,month,allocated,consumed,expires_at,allocation_id,allocation_epoch)
            VALUES (%s,%s,%s,%s,%s,%s,%s)
        """, [workspace.pk, allocation.month, allocation.units, used, allocation.expires_at,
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
              log_retention_days=%s
            WHERE id=%s
        """, [allocation.pk, project.django_admission_epoch,
              {"free": 7, "flex": 30, "team": 90}[plan], project.pk])
        assert cursor.rowcount == 1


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
    for suffix, plan, used in ((1, "team", 13), (7, "free", 2), (6, "flex", 6)):
        seed_authority(target, suffix, plan, used)


run()
