"""Exact post-roster automatic replay publication and independent worker readback."""

import json

from django.db import DatabaseError, connection, transaction
from django.utils import timezone
from psycopg import Error

from apps.billing.go_escrow import GoEscrowConflict
from apps.billing.workspace_entitlements import (
    WorkspacePlanUnavailable,
    effective_resource_plan,
)
from apps.controlplane.go_project_sync import read_locked_configuration
from apps.controlplane.go_scheduled_replay_snapshot import (
    publish_lease_replay_projection,
    publish_scheduled_replay_projection,
    scheduled_replay_projection,
)
from apps.controlplane.go_versioned_project_commission import _database_identity
from apps.destinations.auto_replay import configured_auto_replay, replay_policy_identity
from apps.destinations.models import ProjectReplayRuntime
from apps.webhooks.models import Project


def _source_snapshot(project_id, delivery_key):
    with transaction.atomic():
        project = Project.objects.select_related("account").get(pk=project_id)
        try:
            plan = effective_resource_plan(project.account_id)
        except WorkspacePlanUnavailable:
            plan = "unavailable"
        config = read_locked_configuration(
            project.pk,
            delivery_key,
            None,
            fleet=True,
            versioned_plan=plan,
        )
        policies = {} if config.disabled_reason else config.delivery_replay_policies
        scheduled = scheduled_replay_projection(project, policies, versioned_plan=plan)
        expected = {
            (destination, True): (policy, cap) for destination, policy, cap in scheduled
        }
        identities = {}
        for endpoint in project.endpoints.filter(
            pk__in=policies, is_active=True, transport="http"
        ).select_related("delivery_contract"):
            selected = configured_auto_replay(endpoint, plan)
            if selected is None:
                continue
            identities[str(endpoint.pk)] = replay_policy_identity(endpoint)
            if not any(destination == endpoint.pk for destination, _ in expected):
                expected[(endpoint.pk, False)] = (
                    policies[endpoint.pk],
                    selected.max_replays_per_event,
                )
        return project, plan, policies, expected, identities


def publish_versioned_workspace_replay(
    target,
    publisher,
    workspace_id,
    delivery_key,
    *,
    expected_target_id,
):
    """Publish only after exact billing lineage; no source locks across I/O.

    The actual restricted worker heartbeat, exact generation and source
    commercial witness are read independently. Missing proof withdraws only
    the optional automatic replay receipt, never already funded delivery.
    """
    with target.cursor() as cursor:
        target_identity = _database_identity(cursor)
    with connection.cursor() as cursor:
        if _database_identity(cursor) != target_identity or target_identity[-1] != str(
            expected_target_id
        ):
            raise GoEscrowConflict("Exact same-database replay authority unavailable.")
    # Publisher uses its own authenticated TLS identity, not the owner
    # connection. The database functions also verify that identity each call.
    with publisher.cursor() as cursor:
        cursor.execute(
            "SELECT target_id FROM hookstride_data.versioned_billing_connection_identity()"
        )
        if cursor.fetchone() != (expected_target_id,):
            raise GoEscrowConflict(
                "Exact versioned replay publisher identity unavailable."
            )
    last = None
    refreshed = 0
    while True:
        projects = Project.objects.filter(
            account_id=workspace_id,
            account__is_active=True,
            is_active=True,
            environment=Project.Environment.PRODUCTION,
        )
        if last is not None:
            projects = projects.filter(pk__gt=last)
        batch = list(projects.order_by("pk").values_list("pk", flat=True)[:50])
        if not batch:
            return refreshed
        for project_id in batch:
            try:
                with target.transaction(), target.cursor() as cursor:
                    cursor.execute(
                        """SELECT p.config_generation,p.delivery_authority_handoff_epoch
                           FROM hookstride_data.projects p
                           JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id
                           WHERE p.id=%s AND b.workspace_id=%s AND p.active
                             AND p.versioned_billing_target_id=%s
                             AND p.versioned_delivery_target_id=%s
                             AND p.config_expires_at>clock_timestamp()""",
                        (
                            project_id,
                            workspace_id,
                            expected_target_id,
                            expected_target_id,
                        ),
                    )
                    generation = cursor.fetchone()
                if generation is None:
                    ProjectReplayRuntime.objects.filter(project_id=project_id).delete()
                    continue
                project, plan, policies, expected, identities = _source_snapshot(
                    project_id, delivery_key
                )
                if (
                    project.account_id != workspace_id
                    or project.django_admission_epoch != generation[1]
                ):
                    raise GoEscrowConflict("Versioned replay source handoff differs.")
                # Source transaction has ended before restricted publisher
                # obtains the shared workspace advisory lock and exact scope row.
                with publisher.transaction(), publisher.cursor() as cursor:
                    cursor.execute("SET LOCAL lock_timeout='2s'")
                    cursor.execute("SET LOCAL statement_timeout='3s'")
                    publish_scheduled_replay_projection(
                        cursor,
                        project,
                        generation[0],
                        policies,
                        versioned_plan=plan,
                    )
                    publish_lease_replay_projection(
                        cursor,
                        project,
                        generation[0],
                        policies,
                        versioned_plan=plan,
                    )
                if plan not in {"flex", "team", "custom"}:
                    ProjectReplayRuntime.objects.filter(project_id=project_id).delete()
                    continue
                with target.transaction(), target.cursor() as cursor:
                    cursor.execute(
                        """SELECT hookstride_data.versioned_replay_readback(
                                  p.id,b.workspace_id,p.versioned_billing_target_id,
                                  p.delivery_authority_handoff_epoch,p.config_generation,
                                  r.runtime_manifest_digest,%s),r.runtime_manifest_digest
                           FROM hookstride_data.projects p
                           JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id
                           JOIN hookstride_data.versioned_replay_worker_receipt r
                             ON r.login_oid=p.delivery_authority_login
                             AND r.epoch=p.delivery_authority_epoch
                             AND r.target_id=p.versioned_billing_target_id
                           WHERE p.id=%s AND b.workspace_id=%s AND p.config_generation=%s
                             AND p.delivery_authority_handoff_epoch=%s
                             AND p.versioned_billing_target_id=%s""",
                        (
                            plan,
                            project_id,
                            workspace_id,
                            generation[0],
                            generation[1],
                            expected_target_id,
                        ),
                    )
                    receipt = cursor.fetchone()
                    if (
                        receipt is None
                        or receipt[0] is None
                        or receipt[0] <= timezone.now()
                    ):
                        raise GoEscrowConflict(
                            "Actual versioned replay worker receipt unavailable."
                        )
                    cursor.execute(
                        """SELECT destination_id,true,policy,cap,expires_at
                           FROM hookstride_data.scheduled_replay_projection
                           WHERE project_id=%s AND generation=%s AND expires_at>clock_timestamp()
                           UNION ALL
                           SELECT destination_id,false,policy,cap,expires_at
                           FROM hookstride_data.recovery_replay_projection
                           WHERE project_id=%s AND generation=%s
                             AND expires_at>clock_timestamp()""",
                        (project_id, generation[0], project_id, generation[0]),
                    )
                    rows = cursor.fetchall()
                    observed = {
                        (row[0], row[1]): (bytes(row[2]), row[3]) for row in rows
                    }
                    if len(observed) != len(rows) or observed != expected:
                        raise GoEscrowConflict(
                            "Exact versioned replay projection differs."
                        )
                    expires = min([receipt[0], *[row[4] for row in rows]])
                # Re-read source after the actual worker/readback transaction;
                # never mirror the old policy if a customer changed it meanwhile.
                current, current_plan, _, current_expected, current_identities = (
                    _source_snapshot(
                        project_id,
                        delivery_key,
                    )
                )
                if (
                    current.account_id != workspace_id
                    or current.django_admission_epoch != generation[1]
                    or current_plan != plan
                    or current_expected != expected
                    or current_identities != identities
                    or expires <= timezone.now()
                ):
                    raise GoEscrowConflict(
                        "Versioned replay source changed during publication."
                    )
                ProjectReplayRuntime.objects.update_or_create(
                    project_id=project_id,
                    defaults={
                        "handoff_epoch": generation[1],
                        "plan": plan,
                        "verified_until": expires,
                        "policies": identities,
                        "versioned_target_id": expected_target_id,
                        "versioned_generation": generation[0],
                        "versioned_manifest_digest": receipt[1],
                    },
                )
                refreshed += 1
            except (DatabaseError, Error, GoEscrowConflict, Project.DoesNotExist):
                ProjectReplayRuntime.objects.filter(project_id=project_id).delete()
        last = batch[-1]


def mirror_atomic_paid_replay(cursor, workspace_id, target_id, manifest):
    """Mirror exact already-published readback in the current paid source transaction."""
    if not connection.in_atomic_block:
        raise GoEscrowConflict("Paid replay readback requires the source transaction.")
    projects = Project.objects.select_for_update(nowait=True).filter(
        account_id=workspace_id, account__is_active=True,
        is_active=True, environment=Project.Environment.PRODUCTION,
    ).order_by("pk")[:51]
    projects = list(projects)
    if len(projects) > 50:
        raise GoEscrowConflict("Paid replay project inventory exceeds bounds.")
    for project in projects:
        cursor.execute(
            """SELECT plan,generation,handoff,scheduled,recovery,verified_until
               FROM hookstride_data.versioned_paid_replay_snapshot(%s,%s,%s,%s)""",
            (project.pk, workspace_id, target_id, manifest),
        )
        row = cursor.fetchone()
        if row is None or row[2] != project.django_admission_epoch:
            raise GoEscrowConflict("Paid replay source scope differs.")
        plan, generation, handoff, scheduled, recovery, expires = row
        try:
            if isinstance(scheduled, str):
                scheduled = json.loads(scheduled)
            if isinstance(recovery, str):
                recovery = json.loads(recovery)
        except (ValueError, TypeError) as exc:
            raise GoEscrowConflict("Paid replay source snapshot is invalid.") from exc
        if (
            not isinstance(scheduled, list) or not isinstance(recovery, list)
            or len(scheduled) + len(recovery) > 256
            or any(
                not isinstance(item, dict) or not isinstance(item.get("destination_id"), str)
                for item in [*scheduled, *recovery]
            )
        ):
            raise GoEscrowConflict("Paid replay source snapshot is invalid.")
        cursor.execute(
            "SELECT hookstride_data.versioned_paid_replay_scope_ready(%s,%s,%s,%s)",
            (project.pk, workspace_id, target_id, manifest),
        )
        if cursor.fetchone() != (True,):
            raise GoEscrowConflict("Exact paid replay readback unavailable.")
        destination_ids = {item["destination_id"] for item in [*scheduled, *recovery]}
        if len(destination_ids) != len(scheduled) + len(recovery):
            raise GoEscrowConflict("Paid replay snapshot is ambiguous.")
        if not destination_ids:
            ProjectReplayRuntime.objects.filter(project_id=project.pk).delete()
            continue
        identities = {
            str(endpoint.pk): replay_policy_identity(endpoint)
            for endpoint in project.endpoints.filter(
                pk__in=destination_ids, is_active=True, transport="http",
            ).select_related("delivery_contract")
        }
        if set(identities) != destination_ids or expires is None or expires <= timezone.now():
            raise GoEscrowConflict("Paid replay source scope unavailable.")
        ProjectReplayRuntime.objects.update_or_create(
            project_id=project.pk,
            defaults={
                "handoff_epoch": handoff, "plan": plan, "verified_until": expires,
                "policies": identities, "versioned_target_id": target_id,
                "versioned_generation": generation, "versioned_manifest_digest": manifest,
            },
        )
