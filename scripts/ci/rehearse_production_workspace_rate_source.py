"""Add a second project to the exact existing disposable Free fixture only."""
import os
from uuid import UUID

from django.db import connection, transaction

from apps.billing.models import WorkspaceGoAllocation
from apps.webhooks.models import Account, Project


def identity(prefix, suffix):
    return UUID(f"{prefix}000000-0000-4000-8000-{suffix:012d}")


assert os.environ["RUNNER_ENVIRONMENT"] == "github-hosted"
assert connection.settings_dict["HOST"] == "127.0.0.1"
assert connection.settings_dict["NAME"] == "hookstride_production_fixture"
with transaction.atomic(), connection.cursor() as cursor:
    cursor.execute("SELECT current_database(),session_user")
    assert cursor.fetchone() == ("hookstride_production_fixture", "ci")
    workspace = Account.objects.get(pk=identity("44", 7))
    source = WorkspaceGoAllocation.objects.get(pk=identity("55", 7), workspace=workspace)
    project = Project.objects.create(
        id=identity("11", 8), account=workspace, name="Sibling", slug="sibling",
        django_admission_epoch=identity("66", 7),
    )
    source.project_ids = sorted([*source.project_ids, str(project.pk)])
    source.save(update_fields=["project_ids"])
    cursor.execute("""
        INSERT INTO hookstride_data.projects(id,active,config_expires_at,environment)
        VALUES (%s,true,statement_timestamp()+interval '5 minutes','production')
    """, [project.pk])
    cursor.execute("""
        INSERT INTO hookstride_data.workspace_intake_projects(project_id,workspace_id)
        VALUES (%s,%s)
    """, [project.pk, workspace.pk])
    cursor.execute("""
        INSERT INTO hookstride_data.workspace_intake_grant_projects(allocation_id,project_id)
        VALUES (%s,%s)
    """, [source.pk, project.pk])
    cursor.execute("""
        UPDATE hookstride_data.projects SET
          delivery_authority_login='hookstride_prod_go_worker'::regrole::oid,
          delivery_publisher_login='hookstride_prod_go_publisher'::regrole::oid,
          delivery_authority_epoch=1,delivery_authority_allocation_id=%s,
          delivery_authority_grant_epoch=1,delivery_authority_handoff_epoch=%s
        WHERE id=%s
    """, [source.pk, project.django_admission_epoch, project.pk])
    assert cursor.rowcount == 1
    cursor.execute("""
        UPDATE hookstride_data.projects
        SET config_expires_at=statement_timestamp()+interval '5 minutes'
        WHERE id=ANY(%s)
    """, [[identity("11", index) for index in (1, 6, 7, 8)]])
    assert cursor.rowcount == 4
    for suffix in (6, 7, 8):
        cursor.execute("""
            INSERT INTO hookstride_data.api_keys(digest,project_id,scopes)
            VALUES (%s,%s,ARRAY['events:write'])
        """, [bytes([0xb0+suffix])*32, identity("11", suffix)])
