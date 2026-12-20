"""Default-off staged policy publisher, using separate scoped credentials."""

from django.db import transaction

from apps.controlplane.go_project_sync import read_locked_configuration
from apps.controlplane.go_scheduled_replay_snapshot import (
    publish_lease_replay_projection,
    publish_scheduled_replay_projection,
)
from apps.webhooks.models import Project


def publish_workspace_replay(target, publisher, workspace_id, delivery_key):
    """Project only the exact digests and generation committed by fleet sync.

    The restricted publisher performs both replacements atomically. A racing
    config generation change is rejected by PostgreSQL rather than silently
    resurrecting old entitlements.
    """
    with transaction.atomic(), target.transaction(), target.cursor() as current:
        for project in Project.objects.filter(
            account_id=workspace_id, account__is_active=True, is_active=True,
            environment=Project.Environment.PRODUCTION,
        ).select_related("account").order_by("pk"):
            current.execute(
                """SELECT config_generation FROM hookstride_data.projects
                   WHERE id=%s AND active AND environment='production'
                     AND delivery_publisher_login=to_regrole('hookstride_go_fleet_publisher')::oid""",
                (project.pk,),
            )
            row = current.fetchone()
            if row is None:
                continue
            config = read_locked_configuration(project.pk, delivery_key, None, fleet=True)
            policies = {} if config.disabled_reason else config.delivery_replay_policies
            with publisher.transaction(), publisher.cursor() as cursor:
                cursor.execute("SET LOCAL statement_timeout = '3s'")
                publish_scheduled_replay_projection(cursor, project, row[0], policies)
                publish_lease_replay_projection(cursor, project, row[0], policies)
