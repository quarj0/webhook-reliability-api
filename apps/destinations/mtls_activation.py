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
from apps.controlplane.mtls_fleet_profile import verify_mtls_fleet_profile
from apps.destinations.management.commands.prepare_mtls_staging_runtime import Command
from apps.destinations.models import EndpointMTLSCredential, ProjectMTLSEntitlement
from apps.destinations.mtls_credentials import receiver_url_digest
from apps.destinations.mtls_entitlement import mtls_contract
from apps.webhooks.models import Project

MAX_PENDING_ATTEMPTS = 4
PENDING_LAUNCH_BUDGET_SECONDS = 2


def _short_source_transaction():
    if connection.vendor == "postgresql":
        with connection.cursor() as cursor:
            cursor.execute("SET LOCAL lock_timeout = '1s'")
            cursor.execute("SET LOCAL statement_timeout = '2s'")


def reconcile_workspace_mtls_requests(target, workspace, profile):
    """Read back only a freshly reverified fleet profile after ordinary commit."""
    current = verify_mtls_fleet_profile(
        target, expected_target_id=profile.target_id, worker_login=profile.worker_login,
    )
    if current != profile:
        return
    _reconcile_verified_workspace(target, workspace, profile.publisher_login, profile=profile)


def _reconcile_verified_workspace(target, workspace, publisher, *, profile=None):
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
                SELECT LEAST(a.expires_at,p.config_expires_at), a.outbound_enabled,
                       (a.inbound_enabled AND a.listener_login IS NOT NULL
                        AND a.ingress_writer_login IS NOT NULL
                        AND a.listener_login<>a.ingress_writer_login
                        AND a.listener_login<>a.publisher_login
                        AND a.ingress_writer_login<>a.publisher_login
                        AND (NOT %s OR (
                            a.listener_login=to_regrole(%s)::oid
                            AND a.ingress_writer_login=to_regrole(%s)::oid)))
                FROM hookstride_data.mtls_runtime_authority a
                JOIN hookstride_data.projects p ON p.id=a.project_id
                JOIN hookstride_data.workspace_intake_projects w ON w.project_id=p.id
                WHERE a.project_id=%s AND a.workspace_id=%s AND w.workspace_id=a.workspace_id
                  AND a.publisher_login=to_regrole(%s)::oid
                  AND a.worker_login=p.delivery_authority_login
                  AND (%s::text IS NULL OR a.worker_login=to_regrole(%s)::oid)
                  AND a.expires_at>statement_timestamp() AND p.active
                  AND p.environment='production' AND p.config_expires_at>statement_timestamp()
            """, (
                profile is not None, profile.listener_login if profile else None,
                profile.writer_login if profile else None,
                project.pk, workspace, publisher,
                profile.worker_login if profile else None,
                profile.worker_login if profile else None,
            ))
            authority = cursor.fetchone()
            outbound = inbound = listener_deadline = None
            listener_hostname = ""
            if contract and authority:
                deadline = min(authority[0], contract.valid_until, now + timedelta(minutes=2))
                outbound = deadline if authority[1] else None
                inbound = deadline if authority[2] else None
                if inbound:
                    listener_hostname, listener_deadline = _listener_presence(
                        cursor, project, publisher, inbound,
                        expected_hostname=profile.listener_hostname if profile else "",
                    )
                ProjectMTLSEntitlement.objects.update_or_create(
                    project=project,
                    defaults={
                        "account_id": workspace,
                        "environment": project.environment,
                        "expires_at": contract.valid_until,
                        "revoked_at": None,
                        "verified_contract_id": contract.pk,
                        "verified_handoff_epoch": project.django_admission_epoch,
                        "outbound_verified_until": outbound,
                        "inbound_verified_until": inbound,
                        "listener_hostname": listener_hostname,
                        "listener_verified_until": listener_deadline,
                    },
                )
            else:
                ProjectMTLSEntitlement.objects.filter(
                    project=project, account_id=workspace, environment=project.environment,
                ).update(
                    outbound_verified_until=None, inbound_verified_until=None,
                    verified_contract_id=None, verified_handoff_epoch=None,
                    listener_hostname="", listener_verified_until=None,
                )
            _record_delivery_projections(cursor, project, contract, outbound, now)
    _attempt_pending_requests(
        target, workspace, publisher, now=now,
        worker_login=profile.worker_login if profile else None,
    )


def _listener_presence(cursor, project, publisher, authority_deadline, *, expected_hostname=''):
    # A mixed Go schema or old listener must not poison ordinary fleet sync.
    cursor.execute("SELECT to_regclass('hookstride_data.mtls_listener_presence') IS NOT NULL")
    if cursor.fetchone() != (True,):
        return "", None
    cursor.execute("""
        SELECT h.hostname,h.expires_at
        FROM hookstride_data.mtls_runtime_authority a
        JOIN hookstride_data.mtls_listener_presence h
          ON h.listener_login=a.listener_login AND h.writer_login=a.ingress_writer_login
        WHERE a.project_id=%s AND a.workspace_id=%s AND a.inbound_enabled
          AND a.publisher_login=to_regrole(%s)::oid
          AND a.expires_at>statement_timestamp() AND h.expires_at>statement_timestamp()
          AND (%s='' OR h.hostname=%s)
    """, (project.pk, project.account_id, publisher, expected_hostname, expected_hostname))
    row = cursor.fetchone()
    return (row[0], min(authority_deadline, row[1])) if row else ("", None)


def _record_delivery_projections(cursor, project, contract, deadline, now):
    """Store exact generation + expiry only. No encrypted identity leaves Go."""
    rows = EndpointMTLSCredential.objects.select_for_update(of=("self",)).filter(
        endpoint__project_id=project.pk, required_at__isnull=False,
    ).select_related("endpoint")
    observed = {}
    if deadline:
        cursor.execute("""
            SELECT d.id,m.mtls_generation,LEAST(m.mtls_expires_at,m.expires_at)
            FROM hookstride_data.destination_delivery m
            JOIN hookstride_data.destinations d
              ON d.project_id=m.project_id AND d.id=m.destination_id
            WHERE d.project_id=%s AND m.mtls_workspace=%s AND d.active
              AND d.transport='http' AND m.mtls_required
              AND m.mtls_expires_at>statement_timestamp()
              AND m.expires_at>statement_timestamp() AND octet_length(m.config)>0
        """, (project.pk, project.account_id))
        observed = {destination: (generation, expiry) for destination, generation, expiry in cursor}
    for row in rows:
        receipt = observed.get(row.endpoint_id)
        verified = bool(
            receipt and contract and row.enterprise_contract_id == contract.pk
            and row.endpoint.is_active and row.endpoint.transport == "http"
            and row.revoked_at is None and row.valid_from <= now < row.valid_until
            and row.receiver_url_digest == receiver_url_digest(row.endpoint.url)
            and row.generation == receipt[0]
        )
        generation = row.generation if verified else None
        expires = min(deadline, receipt[1], row.valid_until) if verified else None
        if (row.projection_verified_generation, row.projection_verified_until) != (
            generation, expires,
        ):
            row.projection_verified_generation = generation
            row.projection_verified_until = expires
            row.save(update_fields=["projection_verified_generation", "projection_verified_until"])


def _attempt_pending_requests(target, workspace, publisher, *, now, worker_login=None):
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
            }, worker_login=worker_login)
        except (CommandError, DatabaseError, psycopg.Error):
            # A paused destination may still have outstanding leases or its
            # prerequisite may have changed. Leave the pending fence intact.
            continue
