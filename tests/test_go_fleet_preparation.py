from io import StringIO
from uuid import uuid4

import psycopg
import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.controlplane.go_fleet_preparation import active_project_batches
from apps.controlplane.models import ProjectSubscription
from apps.ingress.models import TestingWorkspaceProject as IsolatedTestingProject
from apps.webhooks.models import APIKey
from tests.test_go_project_sync import go_intake, staging_project  # noqa: F401


@pytest.mark.django_db(transaction=True)
def test_fleet_discovery_is_not_limited_to_a_pilot(staging_project):  # noqa: F811
    free, paid, disabled, inactive_account = (staging_project() for _ in range(4))
    ProjectSubscription.objects.create(project=paid, plan_code="flex", provider="direct")
    disabled.is_active = False
    disabled.save(update_fields=["is_active"])
    inactive_account.account.is_active = False
    inactive_account.account.save(update_fields=["is_active"])
    IsolatedTestingProject.objects.create(
        account=free.account, name="Isolated Testing",
    )

    assert list(active_project_batches(1)) == [
        [pk] for pk in sorted((free.pk, paid.pk))
    ]
    output = StringIO()
    call_command("prepare_go_fleet", batch_size=1, stdout=output)
    assert "Discovered 2 active projects; dry run, no Go writes." in output.getvalue()
    with pytest.raises(CommandError, match="expected-target-id"):
        call_command("prepare_go_fleet", apply=True)
    with pytest.raises(CommandError, match="Batch size"):
        call_command("prepare_go_fleet", batch_size=0)


@pytest.mark.django_db(transaction=True)
def test_fleet_prepares_inactive_rows_without_replacing_authority(
    staging_project, go_intake,  # noqa: F811
):
    client, dsn = go_intake
    existing, free, paid, disabled = (staging_project() for _ in range(4))
    ProjectSubscription.objects.create(project=paid, plan_code="team", provider="direct")
    disabled.is_active = False
    disabled.save(update_fields=["is_active"])
    _, raw = APIKey.issue(project=free, name="Not synchronized")
    call_command("sync_go_project", project=existing.pk)

    with psycopg.connect(dsn) as target:
        identity = target.execute(
            "SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton"
        ).fetchone()[0]
        before = target.execute(
            """SELECT active, monthly_limit, config_generation, config_expires_at
               FROM hookstride_data.projects WHERE id = %s""",
            (existing.pk,),
        ).fetchone()

    with pytest.raises(CommandError, match="target identity"):
        call_command("prepare_go_fleet", apply=True, expected_target_id=uuid4())

    with psycopg.connect(dsn) as target:
        assert target.execute(
            "SELECT id FROM hookstride_data.projects WHERE id = %s", (free.pk,),
        ).fetchone() is None

    for expected_inserted in (2, 0):
        output = StringIO()
        call_command(
            "prepare_go_fleet", apply=True, expected_target_id=identity,
            batch_size=1, stdout=output,
        )
        assert f"inserted {expected_inserted} inactive records" in output.getvalue()

    with psycopg.connect(dsn) as target:
        assert target.execute(
            """SELECT active, monthly_limit, config_generation, config_expires_at
               FROM hookstride_data.projects WHERE id = %s""",
            (existing.pk,),
        ).fetchone() == before
        rows = target.execute(
            """SELECT id, active, monthly_limit, config_generation,
                      config_expires_at = TIMESTAMPTZ '1970-01-01 00:00:00+00'
               FROM hookstride_data.projects WHERE id = ANY(%s)""",
            ([free.pk, paid.pk, disabled.pk],),
        ).fetchall()
        assert {row[0]: row[1:] for row in rows} == {
            free.pk: (False, 0, 0, True),
            paid.pk: (False, 0, 0, True),
        }
        assert target.execute(
            "SELECT digest FROM hookstride_data.api_keys WHERE project_id = %s", (free.pk,),
        ).fetchone() is None

    response = client.get("/api/v1/events/", headers={"Authorization": f"Bearer {raw}"})
    assert response.status_code == 401
