"""Post-commit trusted fleet acknowledgement of explicit paused destination requests."""

from datetime import timedelta
from time import monotonic

import psycopg
from django.core.management.base import CommandError
from django.db import DatabaseError, connection, transaction
from django.db.models import F
from django.utils import timezone

from apps.billing.go_escrow import _lock_target_workspace
from apps.billing.workspace_entitlements import lock_workspace
from apps.destinations.management.commands.prepare_mtls_staging_runtime import Command
from apps.destinations.models import EndpointMTLSCredential, ProjectMTLSEntitlement
from apps.destinations.mtls_entitlement import mtls_contract
from apps.webhooks.models import Project

MAX_PENDING_ATTEMPTS = 4
PENDING_LAUNCH_BUDGET_SECONDS = 2


def _short_source_transaction():
    if connection.vendor == "postgresql":
        with connection.cursor() as cursor:
            cursor.execute("SET LOCAL lock_timeout = '1s'")
            cursor.execute("SET LOCAL statement_timeout = '2s'")


def reconcile_workspace_mtls_requests(target, workspace, publisher):
    """Use only the already verified, pinned dev target in the owner connection.

    This runs after the fleet commit, never in its outer target transaction.
    The existing preparation transaction commits the Go sticky fence before
    the source database acknowledges the requirement. Failed/ambiguous
    attempts leave the request pending; no cancellation or ordinary fallback.
    """
    if target.info.dbname != "hookstride_go_staging":
        return
    _reconcile_verified_workspace(target, workspace, publisher)


def _reconcile_verified_workspace(target, workspace, publisher):
    now = timezone.now()
    with target.transaction(), target.cursor() as cursor, transaction.atomic(durable=True):
        _lock_target_workspace(cursor, workspace)
        _short_source_transaction()
        lock_workspace(workspace, require_active=True)
        projects = Project.objects.select_for_update().filter(
            account_id=workspace, is_active=True, environment=Project.Environment.PRODUCTION,
            django_admission_epoch__isnull=False,
        )
        for project in projects:
            current = ProjectMTLSEntitlement.objects.select_for_update().filter(
                project=project,
            ).first()
            if current and (
                current.account_id != workspace or current.environment != project.environment
            ):
                # Never adopt an existing foreign/mismatched runtime record.
                continue
            contract = mtls_contract(project, now=now)
            cursor.execute("""
                SELECT a.expires_at FROM hookstride_data.mtls_runtime_authority a
                JOIN hookstride_data.projects p ON p.id=a.project_id
                JOIN hookstride_data.workspace_intake_projects w ON w.project_id=p.id
                WHERE a.project_id=%s AND a.workspace_id=%s AND w.workspace_id=a.workspace_id
                  AND a.publisher_login=to_regrole(%s)::oid
                  AND a.worker_login=p.delivery_authority_login AND a.outbound_enabled
                  AND a.expires_at>statement_timestamp() AND p.active
                  AND p.environment='production' AND p.config_expires_at>statement_timestamp()
            """, (project.pk, workspace, publisher))
            authority = cursor.fetchone()
            if contract and authority:
                ProjectMTLSEntitlement.objects.update_or_create(
                    project=project,
                    defaults={
                        "account_id": workspace,
                        "environment": project.environment,
                        "expires_at": contract.valid_until,
                        "revoked_at": None,
                        "outbound_verified_until": min(
                            authority[0], contract.valid_until, now + timedelta(minutes=2),
                        ),
                    },
                )
            else:
                ProjectMTLSEntitlement.objects.filter(
                    project=project, account_id=workspace, environment=project.environment,
                ).update(outbound_verified_until=None)
    _attempt_pending_requests(target, workspace, publisher, now=now)


def _attempt_pending_requests(target, workspace, publisher, *, now):
    pending = EndpointMTLSCredential.objects.filter(
        endpoint__project__account_id=workspace,
        endpoint__project__environment=Project.Environment.PRODUCTION,
        endpoint__project__is_active=True,
        endpoint__is_active=False, activation_requested_at__isnull=False,
        required_at__isnull=True, revoked_at__isnull=True,
        valid_from__lte=now, valid_until__gt=now,
    ).order_by(
        F("activation_last_attempt_at").asc(nulls_first=True), "activation_requested_at", "pk",
    ).values_list(
        "endpoint__project_id", "endpoint_id", "generation",
    )[:MAX_PENDING_ATTEMPTS]
    deadline = monotonic() + PENDING_LAUNCH_BUDGET_SECONDS
    for project, endpoint, generation in list(pending):
        if monotonic() >= deadline:
            break
        try:
            # Advance attempt ordering before trying the cross-database
            # fence. Failed attempts cannot permanently monopolize the batch.
            with transaction.atomic(durable=True):
                _short_source_transaction()
                attempted = EndpointMTLSCredential.objects.filter(
                    endpoint_id=endpoint, endpoint__project_id=project,
                    endpoint__project__account_id=workspace,
                    endpoint__project__environment=Project.Environment.PRODUCTION,
                    endpoint__project__is_active=True, endpoint__is_active=False,
                    generation=generation, activation_requested_at__isnull=False,
                    required_at__isnull=True, revoked_at__isnull=True,
                ).update(activation_last_attempt_at=timezone.now())
            if not attempted:
                continue
            Command()._prepare(target, publisher, {
                "workspace": workspace, "project": project, "destination": endpoint,
                "inbound": False, "requested_generation": generation,
            })
        except (CommandError, DatabaseError, psycopg.Error):
            # A paused destination may still have outstanding leases or its
            # prerequisite may have changed. Leave the pending fence intact.
            continue
