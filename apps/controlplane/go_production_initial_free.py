"""First production Free workspace activation, never a recurring owner connection.

Source balance is the existing durable Django reservation. The restricted
shared-database publisher verifies the entire pristine source again and
atomically establishes its first immutable intake fence and Go grant.
"""
from django.db import connection
from django.db.models import Q

from apps.billing.go_escrow import GoEscrowConflict, reserve_remaining_free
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


def activate_initial_free(target, *, workspace_id, expected_target_id):
    if connection.in_atomic_block:
        raise GoEscrowConflict("Initial Free activation requires a committed source reservation.")
    project_id = pristine_free_project(workspace_id)
    if project_id is None:
        return False
    allocation = reserve_remaining_free(workspace_id=workspace_id,target_id=expected_target_id)
    if allocation.workspace_id != workspace_id or allocation.target_id != expected_target_id:
        raise GoEscrowConflict("Initial Free source reservation identity changed.")
    # Real restricted publisher, not a schema owner/sync DSN. The definitive
    # scope, source guard, first grant and empty-history check is SQL-side.
    with target.transaction(), target.cursor() as cursor:
        cursor.execute("SET LOCAL statement_timeout = '15s'")
        cursor.execute(
            "SELECT hookstride_data.publish_initial_free_workspace(%s,%s,%s)",
            (workspace_id,allocation.pk,expected_target_id),
        )
        if cursor.fetchone() != (project_id,):
            raise GoEscrowConflict("Initial Free publisher refused the exact project.")
    return True
