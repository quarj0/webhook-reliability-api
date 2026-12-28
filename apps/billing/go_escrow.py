"""Reserve workspace allowance in Django before committing a finite Go grant."""

from datetime import UTC, datetime, time
from uuid import UUID, uuid5

from django.db import transaction
from django.db.models import Max
from django.utils import timezone
from psycopg.pq import TransactionStatus

from apps.controlplane.models import ProjectSubscription
from apps.events.django_admission import _locked_workspace_scope
from apps.webhooks.models import Project, UsageMonthly

from .go_escrow_balances import outstanding_flex_credits, refunds_requiring_review, team_escrow
from .models import WorkspaceGoAllocation
from .team_periods import period_bounds, period_used
from .workspace_entitlements import (
    active_paid_subscriptions,
    flex_credits,
    lock_workspace,
    workspace_entitlement,
)


class GoEscrowConflict(ValueError):
    """The requested grant cannot be reconciled with authoritative state."""


def require_direct_billing_scope(workspace_id):
    """Reject external provider metering before reserving or publishing a fleet grant."""
    if ProjectSubscription.objects.filter(
        project__account_id=workspace_id, project__environment=Project.Environment.PRODUCTION,
        provider__in=(ProjectSubscription.Provider.RAPIDAPI, ProjectSubscription.Provider.JOJAPI),
    ).exists():
        raise GoEscrowConflict("External billing requires a separate metering handoff.")


def require_legacy_intake_authority(workspace_id):
    from .custom_runtime import legacy_intake_allowed
    from .event_plan_runtime import legacy_intake_allowed as event_plan_legacy_intake_allowed

    if not legacy_intake_allowed(workspace_id):
        raise GoEscrowConflict("Custom paid-period authority requires exact reconciliation.")
    if not event_plan_legacy_intake_allowed(workspace_id):
        raise GoEscrowConflict("Event plan authority requires exact reconciliation.")


def _next_month(now):
    if now.month == 12:
        return now.date().replace(year=now.year + 1, month=1, day=1)
    return now.date().replace(month=now.month + 1, day=1)


def _calendar_end(month):
    return datetime.combine(_next_month(datetime.combine(month, time.min, UTC)), time.min, UTC)


def _paid_balance(subscription, now):
    """Use exactly the same authoritative balance for manual and fleet reservation."""
    if refunds_requiring_review().filter(
        billing_record__subscription_id=subscription.pk,
        billing_record__plan_code=subscription.plan_code,
    ).exists():
        raise GoEscrowConflict("A confirmed refund requires review before reserving more credits.")
    period_start = None
    expiry = datetime.combine(_next_month(now), time.min, UTC)
    if subscription.plan_code == WorkspaceGoAllocation.Source.TEAM:
        bounds = period_bounds(subscription, now)
        cap = subscription.project.monthly_event_quota
        if bounds is None or cap is None:
            raise GoEscrowConflict("Team grants require a finite current prepaid period.")
        period_start = bounds[0]
        expiry = min(expiry, bounds[1])
        escrow = team_escrow(subscription.pk, period_start)
        available = cap - period_used(subscription, period_start) - escrow["held"] - escrow["spent"]
    else:
        available = flex_credits(subscription) - outstanding_flex_credits(subscription.pk)
    return max(0, available), period_start, expiry


@transaction.atomic(durable=True)
def reserve(*, allocation_id, workspace_id, subscription_id, units, expires_at):
    return _reserve(
        allocation_id=allocation_id, workspace_id=workspace_id, subscription_id=subscription_id,
        units=units, expires_at=expires_at,
    )


def _reserve(*, allocation_id, workspace_id, subscription_id, units, expires_at):
    """Persist an idempotent reservation before attempting either remote operation."""
    allocation_id = UUID(str(allocation_id))
    workspace_id = UUID(str(workspace_id))
    subscription_id = UUID(str(subscription_id))
    if type(units) is not int or not 0 < units < 2**63 or timezone.is_naive(expires_at):
        raise GoEscrowConflict("Expected positive finite units and an aware expiration.")
    lock_workspace(workspace_id)
    require_legacy_intake_authority(workspace_id)
    allocations = WorkspaceGoAllocation.objects.filter(workspace_id=workspace_id)
    previous = allocations.filter(pk=allocation_id).first()
    if previous:
        if (previous.subscription_id, previous.units, previous.expires_at) != (
            subscription_id, units, expires_at,
        ):
            raise GoEscrowConflict("The allocation identity has a different reservation.")
        return previous
    if WorkspaceGoAllocation.objects.filter(pk=allocation_id).exists():
        raise GoEscrowConflict("The allocation identity is unavailable.")

    now = timezone.now().astimezone(UTC)
    month = now.date().replace(day=1)
    if not now < expires_at <= datetime.combine(_next_month(now), time.min, UTC):
        raise GoEscrowConflict("A grant must expire within its UTC metering month.")
    if allocations.filter(month=month).exists():
        raise GoEscrowConflict("This workspace already reserved an allocation for the month.")
    subscription = (
        active_paid_subscriptions(workspace_id, now=now).filter(pk=subscription_id).first()
    )
    if subscription is None:
        raise GoEscrowConflict("The workspace has no eligible subscription with that identity.")
    available, period_start, latest_expiry = _paid_balance(subscription, now)
    if expires_at > latest_expiry:
        raise GoEscrowConflict("Team grants require a finite current prepaid period.")
    if units > available:
        raise GoEscrowConflict("The requested grant exceeds spendable credits.")

    projects = list(
        Project.objects.filter(
            account_id=workspace_id, account__is_active=True, is_active=True,
            environment=Project.Environment.PRODUCTION,
        )
        .order_by("pk").values_list("pk", flat=True)[:201]
    )
    if not 0 < len(projects) <= 200:
        raise GoEscrowConflict("Expected between 1 and 200 active workspace projects.")
    latest_epoch = allocations.aggregate(epoch=Max("epoch", default=0))["epoch"]
    return allocations.create(
        id=allocation_id, workspace_id=workspace_id, subscription=subscription,
        epoch=latest_epoch + 1, month=month, source=subscription.plan_code,
        period_start=period_start, expires_at=expires_at, units=units,
        project_ids=[str(project) for project in projects],
    )


# A stable ID makes a repeated fleet preparation safe after either DB commits.
FLEET_ALLOCATION_NAMESPACE = UUID("4b17d88a-126a-4ddb-9fe1-7074abe1f4ef")


def _require_commissioned_renewal(workspace_id, target_id, now, binding):
    if binding is None:
        return
    previous_id, handoff_epoch = binding
    previous = _read_allocation(workspace_id, previous_id)
    if (
        previous.target_id != target_id or previous.consumed is None
        or previous.expires_at > now or previous.month >= now.date().replace(day=1)
    ):
        raise GoEscrowConflict("Renewal requires the settled prior commissioned allocation.")
    _require_commissioned_source_fence(previous, handoff_epoch)


def _require_commissioned_source_fence(allocation, handoff_epoch):
    projects = _locked_workspace_scope(
        allocation.workspace_id, allocation.project_ids, handoff_epoch,
    )
    if any(project.django_admission_epoch != handoff_epoch for project in projects):
        raise GoEscrowConflict("The commissioned source handoff changed.")


@transaction.atomic(durable=True)
def reserve_remaining_paid(*, workspace_id, target_id, commissioned_binding=None):
    """Reserve a single supported paid balance; never activate Go or fence Django.

    The current schema permits only one source grant per workspace/month.
    Refuse mixed subscriptions, externally metered projects, refunds, and
    stale scope instead of silently reducing or multiplying entitlement.
    The caller must verify the target's dormant guards before reserving.
    """
    workspace_id, target_id = UUID(str(workspace_id)), UUID(str(target_id))
    if not target_id.int:
        raise GoEscrowConflict("A pinned Go target is required.")
    lock_workspace(workspace_id, require_active=True)
    require_legacy_intake_authority(workspace_id)
    now = timezone.now().astimezone(UTC)
    _require_commissioned_renewal(workspace_id, target_id, now, commissioned_binding)
    month = now.date().replace(day=1)
    allocation_id = uuid5(FLEET_ALLOCATION_NAMESPACE, f"{workspace_id}:{month}")
    subscriptions = list(active_paid_subscriptions(workspace_id, now=now)[:2])
    if len(subscriptions) != 1:
        raise GoEscrowConflict("Fleet grants require exactly one active paid subscription.")
    require_direct_billing_scope(workspace_id)
    subscription = subscriptions[0]
    available, period_start, expiry = _paid_balance(subscription, now)
    active = {
        str(pk) for pk in Project.objects.filter(
            account_id=workspace_id, is_active=True, environment=Project.Environment.PRODUCTION,
        ).values_list("pk", flat=True)
    }
    existing = WorkspaceGoAllocation.objects.filter(workspace_id=workspace_id, month=month).first()
    if existing is not None:
        if (
            existing.pk != allocation_id or existing.target_id != target_id
            or existing.subscription_id != subscription.pk
            or existing.source != subscription.plan_code
            or existing.period_start != period_start or existing.expires_at != expiry
            or existing.consumed is not None or existing.refund_seal_requested_at is not None
            or existing.expires_at <= now or set(existing.project_ids) != active
        ):
            raise GoEscrowConflict("The existing reservation does not match this fleet handoff.")
        return existing
    if available <= 0:
        raise GoEscrowConflict("No spendable paid allowance remains.")
    allocation = _reserve(
        allocation_id=allocation_id, workspace_id=workspace_id, subscription_id=subscription.pk,
        units=available, expires_at=expiry,
    )
    allocation.target_id = target_id
    allocation.save(update_fields=["target_id"])
    return allocation



def _free_balance(workspace_id, now):
    from apps.webhooks.usage import workspace_monthly_used

    project = Project.objects.filter(
        account_id=workspace_id, account__is_active=True, is_active=True,
        environment=Project.Environment.PRODUCTION,
    ).order_by("pk").first()
    if project is None:
        raise GoEscrowConflict("No active workspace project.")
    entitlement = workspace_entitlement(project)
    if entitlement.plan != "free" or entitlement.has_paid_plan or entitlement.flex_suspended:
        raise GoEscrowConflict("The workspace is not eligible for Free allowance.")
    require_direct_billing_scope(workspace_id)
    if timezone.localdate() != now.date():
        raise GoEscrowConflict("Free workspace and Go metering calendars differ.")
    used = workspace_monthly_used(workspace_id, now.date().replace(day=1))
    return max(0, entitlement.monthly_limit - used)


@transaction.atomic(durable=True)
def reserve_remaining_free(*, workspace_id, target_id, commissioned_binding=None):
    """Reserve only unused calendar allowance, including usage of archived siblings."""
    workspace_id, target_id = UUID(str(workspace_id)), UUID(str(target_id))
    if not target_id.int:
        raise GoEscrowConflict("A pinned Go target is required.")
    lock_workspace(workspace_id, require_active=True)
    require_legacy_intake_authority(workspace_id)
    now = timezone.now().astimezone(UTC)
    _require_commissioned_renewal(workspace_id, target_id, now, commissioned_binding)
    month = now.date().replace(day=1)
    available = _free_balance(workspace_id, now)
    ids = list(Project.objects.filter(
        account_id=workspace_id, is_active=True, environment=Project.Environment.PRODUCTION,
    ).order_by("pk").values_list("pk", flat=True)[:201])
    if not 0 < len(ids) <= 200:
        raise GoEscrowConflict("Expected between 1 and 200 active workspace projects.")
    scope = [str(pk) for pk in ids]
    allocations = WorkspaceGoAllocation.objects.filter(workspace_id=workspace_id)
    allocation_id = uuid5(FLEET_ALLOCATION_NAMESPACE, f"{workspace_id}:{month}")
    existing = allocations.filter(month=month).first()
    if existing is not None:
        if (
            existing.pk != allocation_id or existing.target_id != target_id
            or existing.source != WorkspaceGoAllocation.Source.FREE
            or existing.consumed is not None or existing.expires_at <= now
            or existing.units > available or set(existing.project_ids) != set(scope)
        ):
            raise GoEscrowConflict("The existing Free reservation does not match this handoff.")
        return existing
    if available <= 0:
        raise GoEscrowConflict("No Free allowance remains this month.")
    return allocations.create(
        id=allocation_id, workspace_id=workspace_id, target_id=target_id,
        source=WorkspaceGoAllocation.Source.FREE,
        epoch=allocations.aggregate(epoch=Max("epoch", default=0))["epoch"] + 1,
        month=month, expires_at=datetime.combine(_next_month(now), time.min, UTC),
        units=available, project_ids=scope,
    )


def allocation_plan_current(allocation, now):
    """Recheck the plan before exposing any previously reserved grant."""
    try:
        require_legacy_intake_authority(allocation.workspace_id)
    except GoEscrowConflict:
        return False
    if allocation.source == WorkspaceGoAllocation.Source.FREE:
        try:
            return _free_balance(allocation.workspace_id, now) >= allocation.units
        except GoEscrowConflict:
            return False
    try:
        require_direct_billing_scope(allocation.workspace_id)
    except GoEscrowConflict:
        return False
    return active_paid_subscriptions(allocation.workspace_id, now=now).filter(
        pk=allocation.subscription_id, plan_code=allocation.source,
    ).exists()


def renew_workspace_allowance(target, *, workspace_id, expected_target_id):
    """Settle expired grants and provision the next calendar month exactly once.

    Only an already bound fleet scope can use renewal. New projects require
    initial ownership preparation. A same-month period change is deliberately
    rejected by the existing single-grant-per-month ledger.
    """
    workspace_id, expected = UUID(str(workspace_id)), UUID(str(expected_target_id))
    if _target_identity(target) != expected:
        raise GoEscrowConflict("Go target identity does not match.")
    now = timezone.now().astimezone(UTC)
    allocations = WorkspaceGoAllocation.objects.filter(workspace_id=workspace_id)
    previous = allocations.filter(month__lt=now.date().replace(day=1)).order_by("-month").first()
    if previous is None or previous.target_id != expected:
        raise GoEscrowConflict("Renewal requires a previously bound workspace.")
    expired = allocations.filter(consumed__isnull=True, expires_at__lte=now).order_by("epoch")
    for allocation in expired:
        if allocation.target_id != expected:
            raise GoEscrowConflict("An expired reservation belongs to another target.")
        seal_and_reconcile(target, workspace_id=workspace_id, allocation_id=allocation.pk)
    scope = set(Project.objects.filter(
        account_id=workspace_id, is_active=True, account__is_active=True,
        environment=Project.Environment.PRODUCTION,
    ).values_list("pk", flat=True))
    if not scope or scope != {UUID(pk) for pk in previous.project_ids}:
        raise GoEscrowConflict("Workspace project scope changed; prepare new ownership first.")
    with target.transaction(), target.cursor() as cursor:
        cursor.execute(
            """SELECT project_id FROM hookstride_data.workspace_intake_projects
               WHERE workspace_id = %s AND project_id = ANY(%s)""",
            (workspace_id, sorted(scope)),
        )
        if {row[0] for row in cursor} != scope:
            raise GoEscrowConflict("Renewal requires the existing target project bindings.")
    reserve = (
        reserve_remaining_paid if active_paid_subscriptions(workspace_id).exists()
        else reserve_remaining_free
    )
    allocation = reserve(workspace_id=workspace_id, target_id=expected)
    provision(target, workspace_id=workspace_id, allocation_id=allocation.pk)
    return allocation


def _read_allocation(workspace_id, allocation_id):
    return WorkspaceGoAllocation.objects.get(pk=allocation_id, workspace_id=workspace_id)


def _target_identity(target):
    if target.info.transaction_status != TransactionStatus.IDLE:
        raise GoEscrowConflict("The Go connection must have no open transaction.")
    with target.transaction():
        target.execute("SET LOCAL statement_timeout = '5s'")
        row = target.execute(
            "SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton"
        ).fetchone()
    if row is None:
        raise GoEscrowConflict("The Go database has no escrow identity.")
    return row[0]


@transaction.atomic(durable=True)
def _bind_target(workspace_id, allocation_id, target_id, *, provisioning=False):
    lock_workspace(workspace_id)
    allocation = _read_allocation(workspace_id, allocation_id)
    if provisioning:
        require_legacy_intake_authority(workspace_id)
        if allocation.refund_seal_requested_at is not None:
            raise GoEscrowConflict("The allocation is awaiting a refund seal.")
        if allocation.consumed is not None:
            raise GoEscrowConflict("The allocation has already settled.")
        # Never reinterpret an existing allocation that contains a historical
        # non-Production row. Such a grant needs explicit reconciliation.
        production = {
            str(pk) for pk in Project.objects.filter(
                account_id=workspace_id, pk__in=allocation.project_ids,
                environment=Project.Environment.PRODUCTION,
            ).values_list("pk", flat=True)
        }
        if production != set(allocation.project_ids):
            raise GoEscrowConflict("The retained grant contains a non-Production scope.")
    if allocation.target_id is None:
        allocation.target_id = target_id
        allocation.save(update_fields=["target_id"])
    elif allocation.target_id != target_id:
        raise GoEscrowConflict("This allocation belongs to a different Go database.")
    return allocation


def _lock_target_workspace(cursor, workspace_id):
    cursor.execute("SET LOCAL lock_timeout = '2s'")
    cursor.execute("SET LOCAL statement_timeout = '5s'")
    cursor.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
        (f"hookstride-go-escrow:{workspace_id}",),
    )


def _target_grant(cursor, allocation, *, seal):
    """Create a grant or tombstone and verify immutable metadata under a row lock."""
    cursor.execute(
        """INSERT INTO hookstride_data.workspace_intake_grants
           (workspace_id, month, allocation_id, allocation_epoch, allocated, expires_at, sealed_at)
           VALUES (%s, %s, %s, %s, %s, %s, CASE WHEN %s THEN clock_timestamp() END)
           ON CONFLICT (workspace_id, month) DO NOTHING""",
        (
            allocation.workspace_id, allocation.month, allocation.pk, allocation.epoch,
            allocation.units, allocation.expires_at, seal,
        ),
    )
    cursor.execute(
        """SELECT allocation_id, allocation_epoch, allocated, expires_at, sealed_at, consumed,
                  expires_at <= clock_timestamp()
           FROM hookstride_data.workspace_intake_grants
           WHERE workspace_id = %s AND month = %s FOR UPDATE""",
        (allocation.workspace_id, allocation.month),
    )
    identity, epoch, units, expiry, sealed, consumed, expired = cursor.fetchone()
    _validate_grant_identity(allocation, (identity, epoch, units, expiry), allow_flex_lag=seal)
    return sealed, consumed, expired


def _fleet_flex_allocation(allocation):
    return (
        allocation.source == WorkspaceGoAllocation.Source.FLEX
        and allocation.target_id is not None
        and allocation.pk == uuid5(
            FLEET_ALLOCATION_NAMESPACE, f"{allocation.workspace_id}:{allocation.month}",
        )
    )


def _validate_grant_identity(allocation, identity, *, allow_flex_lag=False):
    if identity == (allocation.pk, allocation.epoch, allocation.units, allocation.expires_at):
        return
    grant_id, epoch, units, expiry = identity
    # A refund or expiry must also be able to fence the exact pre-upgrade
    # grant if Django committed but target publication was interrupted.
    if (
        allow_flex_lag and allocation.source == "team" and allocation.pending_free_units
        and (grant_id, epoch, units) == (
            allocation.pk, allocation.epoch, allocation.pending_free_units,
        )
        and expiry == _calendar_end(allocation.month)
    ):
        return
    # A committed source-side top-up may not have reached Go yet. Only the
    # monotone fleet Flex path permits a smaller target capacity; identity,
    # expiry, and all manual/Team/Free grants remain strict.
    if (
        allow_flex_lag and _fleet_flex_allocation(allocation)
        and (grant_id, epoch, expiry) == (allocation.pk, allocation.epoch, allocation.expires_at)
        and 0 < units < allocation.units
    ):
        return
    raise GoEscrowConflict("The target already has a different grant for the month.")



def _publish_flex_extension(cursor, allocation):
    cursor.execute(
        """UPDATE hookstride_data.workspace_intake_grants
           SET allocated = %s
           WHERE allocation_id = %s AND allocation_epoch = %s
             AND allocated <= %s AND sealed_at IS NULL AND expires_at > clock_timestamp()""",
        (allocation.units, allocation.pk, allocation.epoch, allocation.units),
    )
    if cursor.rowcount != 1:
        raise GoEscrowConflict("The Flex grant is no longer open.")


def _flex_extension_source(workspace_id, allocation_id, identity):
    lock_workspace(workspace_id, require_active=True)
    allocation = _read_allocation(workspace_id, allocation_id)
    now = timezone.now().astimezone(UTC)
    if (
        not _fleet_flex_allocation(allocation) or allocation.target_id != identity
        or allocation.consumed is not None or allocation.refund_seal_requested_at
        or allocation.month != now.date().replace(day=1) or allocation.expires_at <= now
    ):
        raise GoEscrowConflict("Flex extension requires the current open fleet allocation.")
    subscriptions = list(active_paid_subscriptions(workspace_id, now=now)[:2])
    if len(subscriptions) != 1 or subscriptions[0].pk != allocation.subscription_id:
        raise GoEscrowConflict("Flex extension requires the same paid subscription.")
    subscription = subscriptions[0]
    if subscription.plan_code != WorkspaceGoAllocation.Source.FLEX:
        raise GoEscrowConflict("The current subscription is not Flex.")
    scope = {
        str(pk) for pk in Project.objects.filter(
            account_id=workspace_id, is_active=True,
        ).values_list("pk", flat=True)
    }
    if scope != set(allocation.project_ids):
        raise GoEscrowConflict("The Flex workspace scope changed.")
    return allocation, subscription, now


def _reserve_flex_capacity(allocation, subscription, now):
    available, period_start, expiry = _paid_balance(subscription, now)
    if (period_start, expiry) != (allocation.period_start, allocation.expires_at):
        raise GoEscrowConflict("The Flex grant window changed.")
    if available:
        if allocation.units + available >= 2**63:
            raise GoEscrowConflict("Flex allowance exceeds the metering limit.")
        allocation.units += available
        allocation.save(update_fields=["units"])
    return allocation


@transaction.atomic(durable=True)
def reserve_commissioned_flex_extension(
    *, workspace_id, allocation_id, expected_target_id, handoff_epoch,
):
    """Commit only the source reservation; the restricted SQL publisher revalidates scope.

    The caller must have proven the existing target binding. No target
    connection is held during the Django transaction. A failed publication
    leaves the increment held and the same committed units retryable.
    """
    allocation, subscription, now = _flex_extension_source(
        workspace_id, allocation_id, expected_target_id,
    )
    _require_commissioned_source_fence(allocation, handoff_epoch)
    return _reserve_flex_capacity(allocation, subscription, now)


def extend_flex_allowance(target, *, workspace_id, allocation_id):
    """Publish newly purchased Flex credits without resetting usage or expiry.

    Source-side capacity is committed first. A failed target commit leaves the
    extra credits held; retry publishes the same cumulative capacity, while a
    refund seal can still settle the smaller previously published grant.
    """
    identity = _target_identity(target)
    with target.transaction(), target.cursor() as cursor:
        _lock_target_workspace(cursor, workspace_id)
        with transaction.atomic(durable=True):
            allocation, subscription, now = _flex_extension_source(
                workspace_id, allocation_id, identity,
            )
            cursor.execute(
                """SELECT allocation_id, allocation_epoch, allocated, expires_at, sealed_at,
                          expires_at <= clock_timestamp()
                   FROM hookstride_data.workspace_intake_grants
                   WHERE workspace_id = %s AND month = %s FOR UPDATE""",
                (allocation.workspace_id, allocation.month),
            )
            row = cursor.fetchone()
            if row is None or row[4] is not None or row[5]:
                raise GoEscrowConflict("The Flex grant is no longer open.")
            _validate_grant_identity(allocation, row[:4], allow_flex_lag=True)
            _reserve_flex_capacity(allocation, subscription, now)
        # Go may only spend the source capacity after its durable commit.
        if row[2] != allocation.units:
            _publish_flex_extension(cursor, allocation)
    return allocation


def _target_usage(cursor, workspace_id, month):
    cursor.execute(
        """SELECT p.project_id, u.accepted FROM hookstride_data.workspace_intake_projects p
           JOIN hookstride_data.monthly_usage u ON u.project_id = p.project_id
           WHERE p.workspace_id = %s AND u.month = %s AND u.accepted > 0""",
        (workspace_id, month),
    )
    return {str(project_id): accepted for project_id, accepted in cursor}


def _usage_matches_grant(allocation, consumed, usage):
    return (
        allocation.free_consumed <= consumed <= allocation.units
        and sum(usage.values()) == consumed
        and not (usage.keys() - set(allocation.project_ids))
    )


def provision(target, *, workspace_id, allocation_id):
    """Apply a committed reservation to a separate Go database without activating intake."""
    allocation = _read_allocation(workspace_id, allocation_id)
    workspace_id = allocation.workspace_id
    target_id = _target_identity(target)
    projects = [UUID(project_id) for project_id in allocation.project_ids]
    with target.transaction(), target.cursor() as cursor:
        _lock_target_workspace(cursor, workspace_id)
        cursor.execute(
            """SELECT p.id, p.active, p.config_expires_at, b.workspace_id, COALESCE(u.accepted, 0)
               FROM hookstride_data.projects p
               LEFT JOIN hookstride_data.workspace_intake_projects b ON b.project_id = p.id
               LEFT JOIN hookstride_data.monthly_usage u ON u.project_id = p.id AND u.month = %s
               WHERE p.id = ANY(%s) AND p.environment='production'
               ORDER BY p.id FOR UPDATE OF p""",
            (allocation.month, projects),
        )
        rows = cursor.fetchall()
        if len(rows) != len(projects):
            raise GoEscrowConflict("The target is missing required project configuration.")
        new_bindings = []
        for project_id, active, managed, binding, usage in rows:
            if binding == workspace_id:
                continue
            if binding is not None or managed is None or active or usage:
                raise GoEscrowConflict("New bindings require an inactive, unused managed project.")
            new_bindings.append((project_id, workspace_id))

        # Persist the authority before the Go transaction can publish a grant.
        # Recheck the refund marker after any wait for the target locks.
        allocation = _bind_target(workspace_id, allocation_id, target_id, provisioning=True)
        sealed, _, expired = _target_grant(cursor, allocation, seal=False)
        if sealed is not None or expired:
            raise GoEscrowConflict("The target grant is sealed or expired.")
        if new_bindings:
            cursor.executemany(
                """INSERT INTO hookstride_data.workspace_intake_projects (project_id, workspace_id)
                   VALUES (%s, %s)""",
                new_bindings,
            )
        cursor.executemany(
            """INSERT INTO hookstride_data.workspace_intake_grant_projects
               (allocation_id, project_id) VALUES (%s, %s) ON CONFLICT DO NOTHING""",
            [(allocation.pk, project_id) for project_id in projects],
        )


def prepare_managed_inbound_project(
    target, *, workspace_id, allocation_id, project_id, allow_existing=False,
):
    """Prepare one Go project under a provisioned paid grant without opening intake."""
    target_id = _target_identity(target)
    with target.transaction(), target.cursor() as cursor:
        _lock_target_workspace(cursor, workspace_id)
        # Use the same target -> workspace lock order as provisioning. Preparing
        # only writes a dormant marker, never granting Go or fencing Django.
        with transaction.atomic(durable=True):
            lock_workspace(workspace_id)
            allocation = _read_allocation(workspace_id, allocation_id)
            now = timezone.now().astimezone(UTC)
            if (
                allocation.target_id != target_id
                or allocation.consumed is not None
                or allocation.refund_seal_requested_at is not None
                or allocation.month != now.date().replace(day=1)
                or allocation.expires_at <= now
                or str(project_id) not in allocation.project_ids
                or not Project.objects.filter(
                    pk=project_id, account_id=workspace_id,
                    is_active=True, account__is_active=True,
                    environment=Project.Environment.PRODUCTION,
                ).exists()
                or not allocation_plan_current(allocation, now)
            ):
                raise GoEscrowConflict("The project has no matching current paid reservation.")

            cursor.execute(
                """SELECT g.allocation_id, g.allocation_epoch, g.allocated, g.expires_at
                   FROM hookstride_data.projects p
                   JOIN hookstride_data.workspace_intake_projects b ON b.project_id = p.id
                   JOIN hookstride_data.workspace_intake_grants g
                     ON g.workspace_id = b.workspace_id AND g.month = %s
                   JOIN hookstride_data.workspace_intake_grant_projects gp
                     ON gp.allocation_id = g.allocation_id AND gp.project_id = p.id
                   WHERE p.id = %s AND b.workspace_id = %s AND NOT p.active
                     AND p.environment='production'
                     AND p.config_expires_at > clock_timestamp()
                     AND g.sealed_at IS NULL AND g.expires_at > clock_timestamp()
                     AND g.consumed < g.allocated
                   FOR UPDATE OF p, g""",
                (allocation.month, project_id, workspace_id),
            )
            row = cursor.fetchone()
            if row is None:
                raise GoEscrowConflict("Go needs an inactive project and a live metering grant.")
            _validate_grant_identity(allocation, row)

            cursor.execute(
                """INSERT INTO hookstride_data.managed_inbound_authority
                   (project_id, expires_at, prepared_allocation_id)
                   VALUES (%s, %s, %s) ON CONFLICT (project_id) DO NOTHING""",
                (project_id, allocation.expires_at, allocation.pk),
            )
            if cursor.rowcount != 1:
                if allow_existing:
                    cursor.execute(
                        """SELECT prepared_allocation_id, expires_at
                           FROM hookstride_data.managed_inbound_authority
                           WHERE project_id = %s FOR UPDATE""",
                        (project_id,),
                    )
                    if cursor.fetchone() == (allocation.pk, allocation.expires_at):
                        return
                raise GoEscrowConflict("The Go project is already prepared or commissioned.")


def seal_and_reconcile(target, *, workspace_id, allocation_id):
    """Fence Go intake first, then settle its final counter once in Django."""
    allocation = _read_allocation(workspace_id, allocation_id)
    workspace_id = allocation.workspace_id
    if allocation.consumed is not None:
        return allocation
    allocation = _bind_target(workspace_id, allocation_id, _target_identity(target))
    if allocation.consumed is not None:
        return allocation
    with target.transaction(), target.cursor() as cursor:
        _lock_target_workspace(cursor, workspace_id)
        _, consumed, _ = _target_grant(cursor, allocation, seal=True)
        cursor.execute(
            """UPDATE hookstride_data.workspace_intake_grants SET sealed_at = clock_timestamp()
               WHERE allocation_id = %s AND allocation_epoch = %s AND sealed_at IS NULL""",
            (allocation.pk, allocation.epoch),
        )
        usage = _target_usage(cursor, workspace_id, allocation.month)
        observed_at = cursor.execute("SELECT statement_timestamp()").fetchone()[0]
    # Even if the counters need investigation, leave the target sealed.
    # The Django reservation stays intact until the exact snapshot can settle.
    if not _usage_matches_grant(allocation, consumed, usage):
        raise GoEscrowConflict("Target is sealed but consumption does not match project counters.")
    return _settle(workspace_id, allocation_id, consumed, usage, observed_at=observed_at)


def reconcile_open_usage(target, *, workspace_id, allocation_id):
    """Publish a committed Go usage snapshot while keeping the full reservation held."""
    allocation = _read_allocation(workspace_id, allocation_id)
    if allocation.consumed is not None:
        return allocation
    if allocation.target_id is None or allocation.target_id != _target_identity(target):
        raise GoEscrowConflict("The allocation has no matching provisioned Go database.")
    with target.transaction(), target.cursor() as cursor:
        cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        cursor.execute("SET LOCAL statement_timeout = '5s'")
        row = cursor.execute(
            """SELECT allocation_id, allocation_epoch, allocated, expires_at, sealed_at, consumed,
                      statement_timestamp()
               FROM hookstride_data.workspace_intake_grants
               WHERE workspace_id = %s AND month = %s""",
            (allocation.workspace_id, allocation.month),
        ).fetchone()
        if row is None or row[4] is not None:
            raise GoEscrowConflict("The target grant must exist and be unsealed to observe usage.")
        _validate_grant_identity(allocation, row[:4])
        consumed, observed_at = row[5:]
        usage = _target_usage(cursor, allocation.workspace_id, allocation.month)
    if not _usage_matches_grant(allocation, consumed, usage):
        raise GoEscrowConflict("Target consumption does not match project counters.")
    return _publish_open_usage(allocation.workspace_id, allocation_id, consumed, usage, observed_at)


def _commissioned_reservation_identity(allocation):
    return (
        allocation.pk, allocation.workspace_id, allocation.target_id, allocation.epoch,
        allocation.month, allocation.source, allocation.subscription_id, allocation.period_start,
        allocation.expires_at, allocation.units, tuple(sorted(allocation.project_ids)),
        allocation.refund_seal_requested_at,
    )


def _require_commissioned_snapshot_binding(allocation, binding):
    """Recheck source reservation and frozen scope after the Go snapshot commits."""
    reservation, handoff_epoch = binding
    if _commissioned_reservation_identity(allocation) != reservation:
        raise GoEscrowConflict("The source reservation changed after the Go usage snapshot.")
    projects = _locked_workspace_scope(
        allocation.workspace_id, allocation.project_ids, handoff_epoch,
    )
    if any(project.django_admission_epoch != handoff_epoch for project in projects):
        raise GoEscrowConflict("The source handoff changed after the Go usage snapshot.")


def reconcile_commissioned_usage(
    target, *, workspace_id, allocation_id, expected_target_id, handoff_epoch, seal_expired=False,
):
    """Use the production publisher contract, not table-owner access.

    The restricted target transaction must commit before the Django workspace
    lock is acquired. The source reservation and handoff are then rechecked
    in the same durable transaction as the normal usage/settlement writer.
    This operation never commissions a project or seals unexpired capacity.
    """
    expected_target_id = UUID(str(expected_target_id))
    handoff_epoch = UUID(str(handoff_epoch))
    if not expected_target_id.int or not handoff_epoch.int or type(seal_expired) is not bool:
        raise GoEscrowConflict("Expected a pinned target and a nonzero handoff epoch.")
    allocation = _read_allocation(workspace_id, allocation_id)
    if allocation.target_id != expected_target_id or _target_identity(target) != expected_target_id:
        raise GoEscrowConflict("The allocation has no matching commissioned database.")
    if allocation.consumed is not None:
        return allocation
    binding = (_commissioned_reservation_identity(allocation), handoff_epoch)
    with target.transaction(), target.cursor() as cursor:
        cursor.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
        cursor.execute("SET LOCAL statement_timeout = '5s'")
        cursor.execute(
            """SELECT consumed, project_usage, observed_at, sealed_at
               FROM hookstride_data.snapshot_commissioned_workspace_grant(%s, %s, %s, %s, %s)""",
            (
                allocation.workspace_id, allocation.pk, expected_target_id,
                handoff_epoch, seal_expired,
            ),
        )
        row = cursor.fetchone()
        if row is None or cursor.fetchone() is not None:
            raise GoEscrowConflict("Expected exactly one commissioned usage snapshot.")
        consumed, usage, observed_at, sealed_at = row
        if (
            type(consumed) is not int or not isinstance(usage, dict)
            or any(type(count) is not int or count <= 0 for count in usage.values())
            or not _usage_matches_grant(allocation, consumed, usage)
            or not isinstance(observed_at, datetime) or timezone.is_naive(observed_at)
            or (seal_expired and (
                not isinstance(sealed_at, datetime) or timezone.is_naive(sealed_at)
                or not allocation.expires_at <= sealed_at <= observed_at
            )) or (not seal_expired and sealed_at is not None)
        ):
            raise GoEscrowConflict("The commissioned usage snapshot is inconsistent.")
    if seal_expired:
        return _settle(
            allocation.workspace_id, allocation.pk, consumed, usage,
            observed_at=observed_at, commissioned_binding=binding,
        )
    return _publish_open_usage(
        allocation.workspace_id, allocation.pk, consumed, usage, observed_at,
        commissioned_binding=binding,
    )


@transaction.atomic(durable=True)
def _publish_open_usage(
    workspace_id, allocation_id, consumed, usage, observed_at, *, commissioned_binding=None,
):
    lock_workspace(workspace_id)
    allocation = _read_allocation(workspace_id, allocation_id)
    if commissioned_binding is not None:
        _require_commissioned_snapshot_binding(allocation, commissioned_binding)
    if allocation.consumed is not None:
        return allocation
    prior_usage = allocation.project_usage or {}
    if any(usage.get(project_id, 0) < count for project_id, count in prior_usage.items()):
        if (
            observed_at < allocation.usage_observed_at
            and consumed < allocation.observed_consumed
            and all(count <= prior_usage.get(project_id, 0) for project_id, count in usage.items())
        ):
            return allocation
        raise GoEscrowConflict("Target project consumption moved backwards.")
    _record_project_usage(allocation, usage)
    allocation.observed_consumed = consumed
    allocation.usage_observed_at = max(observed_at, allocation.usage_observed_at or observed_at)
    allocation.project_usage = usage
    allocation.save(update_fields=["observed_consumed", "usage_observed_at", "project_usage"])
    return allocation


def _record_project_usage(allocation, usage):
    projects = Project.objects.filter(pk__in=usage, account_id=allocation.workspace_id)
    if projects.count() != len(usage):
        raise GoEscrowConflict("A metered project no longer belongs to the workspace.")
    for project_id, accepted in usage.items():
        if accepted == (allocation.project_usage or {}).get(project_id):
            continue
        row, _ = UsageMonthly.objects.get_or_create(
            project_id=project_id, period_start=allocation.month,
        )
        row.go_events_ingested = accepted
        row.save(update_fields=["go_events_ingested", "updated_at"])


@transaction.atomic(durable=True)
def _settle(
    workspace_id, allocation_id, consumed, usage, *, observed_at=None, commissioned_binding=None,
):
    lock_workspace(workspace_id)
    return _settle_locked(
        workspace_id, allocation_id, consumed, usage, observed_at=observed_at,
        commissioned_binding=commissioned_binding,
    )


def _settle_locked(
    workspace_id, allocation_id, consumed, usage, *, observed_at, commissioned_binding=None,
):
    """Internal only: caller owns exact workspace lock and durable transaction."""
    allocation = _read_allocation(workspace_id, allocation_id)
    if commissioned_binding is not None:
        _require_commissioned_snapshot_binding(allocation, commissioned_binding)
    if allocation.consumed is not None:
        if (allocation.consumed, allocation.project_usage) != (consumed, usage):
            raise GoEscrowConflict("The final consumption differs from the previous settlement.")
        return allocation
    prior_usage = allocation.project_usage or {}
    if any(usage.get(project_id, 0) < count for project_id, count in prior_usage.items()):
        raise GoEscrowConflict("Final target consumption is below the published snapshot.")
    if allocation.source == WorkspaceGoAllocation.Source.FLEX and consumed:
        subscription = allocation.subscription
        credits = flex_credits(subscription)
        if consumed > credits:
            raise GoEscrowConflict("Flex credits changed below the reserved amount.")
        subscription.metadata = {**subscription.metadata, "flex_credits": credits - consumed}
        subscription.save(update_fields=["metadata", "updated_at"])
    _record_project_usage(allocation, usage)
    allocation.consumed = consumed
    allocation.observed_consumed = None
    observed_at = observed_at or timezone.now()
    allocation.usage_observed_at = max(observed_at, allocation.usage_observed_at or observed_at)
    allocation.project_usage = usage
    allocation.save(
        update_fields=["consumed", "observed_consumed", "usage_observed_at", "project_usage"],
    )
    return allocation


def upgrade_free_to_team(target, *, workspace_id, allocation_id, scope):
    """Keep the monthly grant identity and meter only new consumption against Team.

    Reserve in Django before committing the target increase. A failed target
    commit can retry only from the exact old Free grant or the new Team grant.
    """
    identity = _target_identity(target)
    with target.transaction(), target.cursor() as cursor:
        _lock_target_workspace(cursor, workspace_id)
        with transaction.atomic(durable=True):
            lock_workspace(workspace_id, require_active=True)
            allocation = _read_allocation(workspace_id, allocation_id)
            now = timezone.now().astimezone(UTC)
            end = datetime.combine(_next_month(now), time.min, UTC)
            if (
                allocation.target_id != identity
                or allocation.pk != uuid5(
                    FLEET_ALLOCATION_NAMESPACE, f"{workspace_id}:{allocation.month}",
                )
                or allocation.month != now.date().replace(day=1)
                or allocation.consumed is not None or allocation.refund_seal_requested_at
                or allocation.expires_at <= now
                or set(allocation.project_ids) != {str(pk) for pk in scope}
            ):
                raise GoEscrowConflict("Team upgrade requires the current open fleet grant.")
            require_direct_billing_scope(workspace_id)
            subscriptions = list(active_paid_subscriptions(workspace_id, now=now)[:2])
            if len(subscriptions) != 1 or subscriptions[0].plan_code != "team":
                raise GoEscrowConflict("Team upgrade requires one active Team subscription.")
            subscription = subscriptions[0]
            cursor.execute(
                """SELECT allocated, expires_at, consumed
                   FROM hookstride_data.workspace_intake_grants
                   WHERE workspace_id=%s AND month=%s AND allocation_id=%s AND allocation_epoch=%s
                     AND sealed_at IS NULL AND expires_at > clock_timestamp() FOR UPDATE""",
                (workspace_id, allocation.month, allocation.pk, allocation.epoch),
            )
            row = cursor.fetchone()
            if row is None:
                raise GoEscrowConflict("Missing open target grant for Team upgrade.")
            units, expiry, consumed = row
            usage = _target_usage(cursor, workspace_id, allocation.month)
            if not _usage_matches_grant(allocation, consumed, usage) or any(
                usage.get(key, 0) < value for key, value in (allocation.project_usage or {}).items()
            ):
                raise GoEscrowConflict("Team upgrade usage counters do not match.")
            if allocation.source == "free":
                if units != allocation.units or expiry != end or allocation.expires_at != end:
                    raise GoEscrowConflict("Free grant changed before Team upgrade.")
                available, start, deadline = _paid_balance(subscription, now)
                if available <= 0 or available + consumed < units:
                    raise GoEscrowConflict("Team budget cannot cover the existing grant.")
                allocation.pending_free_units = units
                allocation.free_consumed = consumed
                allocation.units = consumed + available
                allocation.source = "team"
                allocation.subscription = subscription
                allocation.period_start = start
                allocation.expires_at = deadline
                _record_project_usage(allocation, usage)
                allocation.observed_consumed = consumed
                allocation.usage_observed_at = now
                allocation.project_usage = usage
                allocation.save()
            elif (
                allocation.source != "team" or allocation.subscription_id != subscription.pk
                or (units, expiry) not in {
                    (allocation.pending_free_units, end), (allocation.units, allocation.expires_at),
                }
            ):
                raise GoEscrowConflict("Team upgrade identity changed.")
            else:
                _, start, deadline = _paid_balance(subscription, now)
                if (start, deadline) != (allocation.period_start, allocation.expires_at):
                    raise GoEscrowConflict("Team period changed during upgrade.")
        _publish_team_upgrade(cursor, allocation)
    # Clear the retry marker only after both independent commits succeeded.
    WorkspaceGoAllocation.objects.filter(pk=allocation.pk, workspace_id=workspace_id).update(
        pending_free_units=None,
    )
    allocation.pending_free_units = None
    return allocation


def _publish_team_upgrade(cursor, allocation):
    cursor.execute(
        """UPDATE hookstride_data.workspace_intake_grants SET allocated=%s, expires_at=%s
           WHERE allocation_id=%s AND sealed_at IS NULL
             AND expires_at > clock_timestamp()""",
        (allocation.units, allocation.expires_at, allocation.pk),
    )
    if cursor.rowcount != 1:
        raise GoEscrowConflict("Team upgrade lost its target grant.")
