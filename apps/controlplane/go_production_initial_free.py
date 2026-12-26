"""First production Free workspace activation, never a recurring owner connection.

Source balance is the existing durable Django reservation. The restricted
shared-database publisher verifies the entire pristine source again and
atomically establishes its first immutable intake fence and Go grant.
"""
from datetime import UTC

import psycopg
from django.db import connection, transaction
from django.db.models import Q
from django.utils import timezone

from apps.billing.go_escrow import GoEscrowConflict, _target_identity, reserve_remaining_free
from apps.billing.models import WorkspaceGoAllocation
from apps.controlplane.models import AccountMembership, BillingRecord, ProjectSubscription
from apps.ingress.models import IncomingMessage, IncomingReceipt, LocalForwardingSession
from apps.webhooks.models import AcceptanceReceipt, Event, Project, UsageMonthly


def pristine_free_project(workspace_id):
    """Cheap read-only eligibility before making any durable reservation.

    The SQL publisher is authoritative after locks; this preliminary check
    does not confer scope or permit metering. Reject historical or paid work.
    """
    projects = list(Project.objects.filter(account_id=workspace_id).order_by("pk")[:2])
    if len(projects) != 1:
        return None
    project = projects[0]
    if (
        not project.is_active or not project.account.is_active
        or project.environment != Project.Environment.PRODUCTION
        or project.django_admission_epoch is not None
        or not project.monthly_event_quota
        or not AccountMembership.objects.filter(account_id=workspace_id,is_active=True,role="owner",
                                                user__is_active=True).exists()
        or not ProjectSubscription.objects.filter(
            project=project,provider=ProjectSubscription.Provider.DIRECT,
            plan_code="free",status=ProjectSubscription.Status.ACTIVE,
            external_customer_id="",external_subscription_id="",current_period_end__isnull=True,
        ).exists()
        or BillingRecord.objects.filter(subscription__project=project).exists()
        or Event.objects.filter(endpoint__project=project).exists()
        or AcceptanceReceipt.objects.filter(project=project).exists()
        or IncomingMessage.objects.filter(source__project=project).exists()
        or IncomingReceipt.objects.filter(source__project=project).exists()
        or LocalForwardingSession.objects.filter(
            source__project=project, revoked_at__isnull=True,
        ).exists()
    ):
        return None
    if UsageMonthly.objects.filter(project=project).filter(
        Q(events_ingested__gt=0)|Q(monthly_plan_events__gt=0)|Q(go_events_ingested__gt=0)
        |Q(delivery_attempts__gt=0)|Q(events_delivered__gt=0)|Q(events_failed__gt=0)
    ).exists():
        return None
    return project.pk


def _release_unpublished(allocation, expected_target_id):
    """Exact source-owner same-DB proof; never cancel a possibly active grant."""
    with transaction.atomic(durable=True), connection.cursor() as cursor:
        cursor.execute(
            "SELECT hookstride_data.release_unpublished_initial_free(%s,%s,%s)",
            (allocation.workspace_id,allocation.pk,expected_target_id),
        )
        return cursor.fetchone()==(True,)


def activate_initial_free(target, *, workspace_id, expected_target_id):
    if connection.in_atomic_block or _target_identity(target) != expected_target_id:
        raise GoEscrowConflict("Expected a committed source and idle pinned publisher.")
    with connection.cursor() as cursor:
        cursor.execute("""SELECT id,current_database(),
              (SELECT oid FROM pg_database WHERE datname=current_database()),
              inet_server_addr()::text,inet_server_port()
              FROM hookstride_data.workspace_escrow_authority WHERE singleton""")
        source_binding=cursor.fetchone()
        cursor.execute("""SELECT current_user=(SELECT pg_get_userbyid(relowner) FROM pg_class
             WHERE oid='public.billing_workspacegoallocation'::regclass)
             AND current_user=(SELECT pg_get_userbyid(relowner) FROM pg_class
             WHERE oid='public.webhooks_project'::regclass)
             AND current_user=(SELECT pg_get_userbyid(relowner) FROM pg_class
             WHERE oid='hookstride_data.projects'::regclass)""")
        if cursor.fetchone()!=(True,):
            raise GoEscrowConflict("Initial Free shared source/schema ownership refused.")
    with target.transaction(),target.cursor() as cursor:
        cursor.execute("""SELECT id,current_database(),
              (SELECT oid FROM pg_database WHERE datname=current_database()),
              inet_server_addr()::text,inet_server_port()
              FROM hookstride_data.workspace_escrow_authority WHERE singleton""")
        target_binding=cursor.fetchone()
    if (source_binding is None or source_binding[0]!=expected_target_id
            or target_binding!=source_binding):
        raise GoEscrowConflict("Initial Free requires the same pinned source database.")
    project_id = pristine_free_project(workspace_id)
    now=timezone.now().astimezone(UTC)
    existing=list(WorkspaceGoAllocation.objects.filter(
        workspace_id=workspace_id,
    ).order_by("epoch")[:2])
    if len(existing)>1:
        raise GoEscrowConflict("Multiple initial reservations need explicit reconciliation.")
    if existing and (
        project_id is None or existing[0].month!=now.date().replace(day=1)
        or existing[0].expires_at<=now
    ) and not _release_unpublished(existing[0],expected_target_id):
        raise GoEscrowConflict("Initial reservation could not be proven unpublished.")
    if project_id is None:
        return False
    try:
        allocation = reserve_remaining_free(workspace_id=workspace_id,target_id=expected_target_id)
    except GoEscrowConflict:
        # The current quota may have changed after an earlier source-only
        # reservation. Release only with the same exact never-published proof.
        if existing:
            _release_unpublished(existing[0],expected_target_id)
        raise
    if allocation.workspace_id != workspace_id or allocation.target_id != expected_target_id:
        raise GoEscrowConflict("Initial Free source reservation identity changed.")
    # Real restricted publisher, not a schema owner/sync DSN. If the target
    # fails or the result is ambiguous, source-owner compensation must prove
    # under the same workspace lock that no authority or grant ever appeared.
    try:
        with target.transaction(), target.cursor() as cursor:
            cursor.execute("SET LOCAL statement_timeout = '15s'")
            cursor.execute(
                "SELECT hookstride_data.publish_initial_free_workspace(%s,%s,%s)",
                (workspace_id,allocation.pk,expected_target_id),
            )
            if cursor.fetchone() != (project_id,):
                raise GoEscrowConflict("Initial Free publisher refused the exact project.")
    except (psycopg.Error,GoEscrowConflict):
        # False includes the uncertain-but-committed case; preserve source
        # reservation and re-read binding during the next regular sweep.
        _release_unpublished(allocation,expected_target_id)
        raise
    return True
