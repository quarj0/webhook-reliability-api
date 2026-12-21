"""Stage project policy only for the exact commissioned Go generation."""

from django.db import connection, transaction
from django.utils import timezone

from apps.billing.workspace_entitlements import effective_resource_plan
from apps.controlplane.go_project_sync import read_locked_configuration
from apps.controlplane.go_scheduled_replay_snapshot import (
    publish_lease_replay_projection,
    publish_scheduled_replay_projection,
)
from apps.destinations.auto_replay import configured_auto_replay, replay_policy_identity
from apps.destinations.models import ProjectReplayRuntime
from apps.webhooks.models import Project


def publish_workspace_replay(target, publisher, workspace_id, delivery_key):
    """Publish exact sealed policies and mirror only short-lived, read-back evidence.

    The worker uses a separate restricted login and refreshes its own receipt.
    A publisher never synthesizes a worker receipt. A mismatched generation or
    changed digest is rejected by the target transaction.
    """
    with transaction.atomic(), target.transaction(), target.cursor() as current:
        if connection.vendor == "postgresql":
            with connection.cursor() as source:
                source.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        for project in Project.objects.filter(
            account_id=workspace_id, account__is_active=True, is_active=True,
            environment=Project.Environment.PRODUCTION,
        ).select_related("account").order_by("pk"):
            current.execute(
                """SELECT p.config_generation FROM hookstride_data.projects p
                   JOIN hookstride_data.workspace_intake_projects w ON w.project_id=p.id
                   WHERE p.id=%s AND w.workspace_id=%s
                     AND p.active AND p.environment='production'
                     AND p.delivery_authority_handoff_epoch=%s
                     AND p.delivery_publisher_login=
                         to_regrole('hookstride_go_fleet_publisher')::oid""",
                (project.pk, workspace_id, project.django_admission_epoch),
            )
            row = current.fetchone()
            if row is None:
                ProjectReplayRuntime.objects.filter(project=project).delete()
                continue
            config = read_locked_configuration(project.pk, delivery_key, None, fleet=True)
            policies = {} if config.disabled_reason else config.delivery_replay_policies
            with publisher.transaction(), publisher.cursor() as cursor:
                cursor.execute("SET LOCAL statement_timeout = '3s'")
                publish_scheduled_replay_projection(cursor, project, row[0], policies)
                publish_lease_replay_projection(cursor, project, row[0], policies)
            plan = effective_resource_plan(project.account_id)
            if plan not in {"flex", "team"} or config.disabled_reason:
                ProjectReplayRuntime.objects.filter(project=project).delete()
                continue
            # Independently confirm actual commissioned scope, current budget
            # authority and a recent worker receipt on the same pinned epoch.
            current.execute(
                """SELECT LEAST(r.expires_at,p.config_expires_at,g.expires_at)
                   FROM hookstride_data.projects p
                   JOIN hookstride_data.workspace_intake_projects w ON w.project_id=p.id
                   JOIN hookstride_data.workspace_intake_grants g
                     ON (g.workspace_id,g.allocation_id,g.allocation_epoch)=
                        (w.workspace_id,p.delivery_authority_allocation_id,
                         p.delivery_authority_grant_epoch)
                   JOIN hookstride_data.workspace_intake_grant_projects gp
                     ON (gp.allocation_id,gp.project_id)=(g.allocation_id,p.id)
                   JOIN hookstride_data.staging_replay_worker_receipt r
                     ON (r.login_oid,r.epoch)=
                        (p.delivery_authority_login,p.delivery_authority_epoch)
                   WHERE p.id=%s AND w.workspace_id=%s AND p.config_generation=%s
                     AND p.delivery_authority_handoff_epoch=%s
                     AND p.active AND p.environment='production' AND g.sealed_at IS NULL
                     AND p.delivery_authority_login=
                         to_regrole('hookstride_go_fleet_worker')::oid
                     AND p.delivery_publisher_login=
                         to_regrole('hookstride_go_fleet_publisher')::oid
                     AND LEAST(r.expires_at,p.config_expires_at,g.expires_at)>clock_timestamp()""",
                (project.pk, workspace_id, row[0], project.django_admission_epoch),
            )
            receipt = current.fetchone()
            if receipt is None or receipt[0] is None or receipt[0] <= timezone.now():
                ProjectReplayRuntime.objects.filter(project=project).delete()
                continue
            identities = {
                str(endpoint.pk): replay_policy_identity(endpoint)
                for endpoint in project.endpoints.filter(
                    pk__in=policies, is_active=True, transport="http",
                ).select_related("delivery_contract")
                if configured_auto_replay(endpoint, plan) is not None
            }
            ProjectReplayRuntime.objects.update_or_create(
                project=project,
                defaults={
                    "handoff_epoch": project.django_admission_epoch,
                    "plan": plan,
                    "verified_until": receipt[0],
                    "policies": identities,
                },
            )
