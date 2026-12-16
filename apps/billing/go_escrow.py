"""Reserve workspace allowance in Django before committing a finite Go grant."""

from datetime import UTC, datetime, time
from uuid import UUID, uuid5

from django.db import transaction
from django.db.models import Max
from django.utils import timezone
from psycopg.pq import TransactionStatus

from apps.controlplane.models import ProjectSubscription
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


def _next_month(now):
    if now.month == 12:
        return now.date().replace(year=now.year + 1, month=1, day=1)
    return now.date().replace(month=now.month + 1, day=1)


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


def _reserve(*, allocation_id, workspace_id, subscription_id, units, expires_at,
             fleet_successor=False):
    """Persist an idempotent reservation before attempting either remote operation."""
    allocation_id = UUID(str(allocation_id))
    workspace_id = UUID(str(workspace_id))
    subscription_id = UUID(str(subscription_id))
    if type(units) is not int or not 0 < units < 2**63 or timezone.is_naive(expires_at):
        raise GoEscrowConflict("Expected positive finite units and an aware expiration.")
    lock_workspace(workspace_id)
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
    existing_month = allocations.filter(month=month)
    if existing_month.exists() and (
        not fleet_successor or existing_month.filter(consumed__isnull=True).exists()
    ):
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
        Project.objects.filter(account_id=workspace_id, account__is_active=True, is_active=True)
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


def is_fleet_allocation(allocation):
    prefix = f"{allocation.workspace_id}:{allocation.month}"
    return allocation.pk in {
        uuid5(FLEET_ALLOCATION_NAMESPACE, prefix),
        uuid5(FLEET_ALLOCATION_NAMESPACE, f"{prefix}:{allocation.epoch}"),
    }


@transaction.atomic(durable=True)
def reserve_remaining_paid(*, workspace_id, target_id, allow_successor=False):
    """Reserve a single supported paid balance; never activate Go or fence Django.

    A successor is reserved only through the verified existing-fleet renewal path.
    Refuse mixed subscriptions, externally metered projects, refunds, and
    stale scope instead of silently reducing or multiplying entitlement.
    The caller must verify the target's dormant guards before reserving.
    """
    workspace_id, target_id = UUID(str(workspace_id)), UUID(str(target_id))
    if not target_id.int:
        raise GoEscrowConflict("A pinned Go target is required.")
    lock_workspace(workspace_id, require_active=True)
    now = timezone.now().astimezone(UTC)
    month = now.date().replace(day=1)
    allocation_id = uuid5(FLEET_ALLOCATION_NAMESPACE, f"{workspace_id}:{month}")
    subscriptions = list(active_paid_subscriptions(workspace_id, now=now)[:2])
    if len(subscriptions) != 1:
        raise GoEscrowConflict("Fleet grants require exactly one active paid subscription.")
    if ProjectSubscription.objects.filter(
        project__account_id=workspace_id,
        provider__in=(ProjectSubscription.Provider.RAPIDAPI, ProjectSubscription.Provider.JOJAPI),
    ).exists():
        raise GoEscrowConflict("External billing requires a separate metering handoff.")
    subscription = subscriptions[0]
    available, period_start, expiry = _paid_balance(subscription, now)
    active = {
        str(pk) for pk in Project.objects.filter(
            account_id=workspace_id, is_active=True,
        ).values_list("pk", flat=True)
    }
    allocations = WorkspaceGoAllocation.objects.filter(workspace_id=workspace_id)
    month_rows = allocations.filter(month=month)
    existing = month_rows.filter(consumed__isnull=True).first()
    if existing is not None:
        if (
            not is_fleet_allocation(existing) or existing.target_id != target_id
            or existing.subscription_id != subscription.pk
            or existing.source != subscription.plan_code
            or existing.period_start != period_start or existing.expires_at != expiry
            or existing.consumed is not None or existing.refund_seal_requested_at is not None
            or existing.expires_at <= now
            or (
                set(existing.project_ids) != active and (
                    not allow_successor
                    or not retained_scope_matches(workspace_id, active, existing.project_ids)
                )
            )
        ):
            raise GoEscrowConflict("The existing reservation does not match this fleet handoff.")
        return existing
    if month_rows.exists():
        if not allow_successor or any(
            row.target_id != target_id or not is_fleet_allocation(row)
            or row.consumed is None for row in month_rows
        ):
            raise GoEscrowConflict("Same-month renewal requires settled, pinned fleet grants.")
        _settled_usage_baseline(month_rows.values_list("consumed", "project_usage"))
        epoch = allocations.aggregate(epoch=Max("epoch", default=0))["epoch"] + 1
        allocation_id = uuid5(FLEET_ALLOCATION_NAMESPACE, f"{workspace_id}:{month}:{epoch}")
    if available <= 0:
        raise GoEscrowConflict("No spendable paid allowance remains.")
    allocation = _reserve(
        allocation_id=allocation_id, workspace_id=workspace_id, subscription_id=subscription.pk,
        units=available, expires_at=expiry, fleet_successor=allow_successor,
    )
    allocation.target_id = target_id
    allocation.save(update_fields=["target_id"])
    return allocation



def _free_balance(workspace_id, now):
    from apps.webhooks.usage import workspace_monthly_used

    project = Project.objects.filter(
        account_id=workspace_id, account__is_active=True, is_active=True,
    ).order_by("pk").first()
    if project is None:
        raise GoEscrowConflict("No active workspace project.")
    entitlement = workspace_entitlement(project)
    if entitlement.plan != "free" or entitlement.has_paid_plan or entitlement.flex_suspended:
        raise GoEscrowConflict("The workspace is not eligible for Free allowance.")
    if ProjectSubscription.objects.filter(
        project__account_id=workspace_id,
        provider__in=(ProjectSubscription.Provider.RAPIDAPI, ProjectSubscription.Provider.JOJAPI),
    ).exists():
        raise GoEscrowConflict("External billing requires a separate metering handoff.")
    if timezone.localdate() != now.date():
        raise GoEscrowConflict("Free workspace and Go metering calendars differ.")
    used = workspace_monthly_used(workspace_id, now.date().replace(day=1))
    settled = WorkspaceGoAllocation.objects.filter(
        workspace_id=workspace_id, month=now.date().replace(day=1),
        source=WorkspaceGoAllocation.Source.FREE, consumed__isnull=False,
    ).values_list("consumed", flat=True)
    return max(0, entitlement.monthly_limit - used - sum(settled))


@transaction.atomic(durable=True)
def reserve_remaining_free(*, workspace_id, target_id, allow_successor=False):
    """Reserve only unused calendar allowance, including usage of archived siblings."""
    workspace_id, target_id = UUID(str(workspace_id)), UUID(str(target_id))
    if not target_id.int:
        raise GoEscrowConflict("A pinned Go target is required.")
    lock_workspace(workspace_id, require_active=True)
    now = timezone.now().astimezone(UTC)
    month = now.date().replace(day=1)
    available = _free_balance(workspace_id, now)
    ids = list(Project.objects.filter(
        account_id=workspace_id, is_active=True,
    ).order_by("pk").values_list("pk", flat=True)[:201])
    if not 0 < len(ids) <= 200:
        raise GoEscrowConflict("Expected between 1 and 200 active workspace projects.")
    scope = [str(pk) for pk in ids]
    allocations = WorkspaceGoAllocation.objects.filter(workspace_id=workspace_id)
    allocation_id = uuid5(FLEET_ALLOCATION_NAMESPACE, f"{workspace_id}:{month}")
    month_rows = allocations.filter(month=month)
    existing = month_rows.filter(consumed__isnull=True).first()
    if existing is not None:
        if (
            not is_fleet_allocation(existing) or existing.target_id != target_id
            or existing.source != WorkspaceGoAllocation.Source.FREE
            or existing.consumed is not None or existing.expires_at <= now
            or existing.units > available
            or (
                set(existing.project_ids) != set(scope) and (
                    not allow_successor
                    or not retained_scope_matches(workspace_id, scope, existing.project_ids)
                )
            )
        ):
            raise GoEscrowConflict("The existing Free reservation does not match this handoff.")
        return existing
    if month_rows.exists():
        if not allow_successor or len(scope) != 1 or any(
            row.target_id != target_id or not is_fleet_allocation(row)
            or row.consumed is None for row in month_rows
        ):
            raise GoEscrowConflict("Same-month Free renewal requires one eligible bound project.")
        _settled_usage_baseline(month_rows.values_list("consumed", "project_usage"))
        epoch = allocations.aggregate(epoch=Max("epoch", default=0))["epoch"] + 1
        allocation_id = uuid5(FLEET_ALLOCATION_NAMESPACE, f"{workspace_id}:{month}:{epoch}")
    if available <= 0:
        raise GoEscrowConflict("No Free allowance remains this month.")
    return allocations.create(
        id=allocation_id, workspace_id=workspace_id, target_id=target_id,
        source=WorkspaceGoAllocation.Source.FREE,
        epoch=allocations.aggregate(epoch=Max("epoch", default=0))["epoch"] + 1,
        month=month, expires_at=datetime.combine(_next_month(now), time.min, UTC),
        units=available, project_ids=scope,
    )


def retained_scope_matches(workspace_id, active_scope, recorded_scope):
    """Keep archived project identities in the ledger until final settlement."""
    active = {str(pk) for pk in active_scope}
    recorded = {str(pk) for pk in recorded_scope}
    if not active <= recorded:
        return False
    archived = recorded - active
    return Project.objects.filter(
        pk__in=archived, account_id=workspace_id, is_active=False,
    ).count() == len(archived)


def allocation_plan_current(allocation, now):
    """Recheck the plan before exposing any previously reserved grant."""
    if allocation.source == WorkspaceGoAllocation.Source.FREE:
        try:
            return _free_balance(allocation.workspace_id, now) >= allocation.units
        except GoEscrowConflict:
            return False
    subscription = active_paid_subscriptions(allocation.workspace_id, now=now).filter(
        pk=allocation.subscription_id, plan_code=allocation.source,
    ).first()
    if subscription is None:
        return False
    if allocation.source == WorkspaceGoAllocation.Source.TEAM:
        bounds = period_bounds(subscription, now)
        return (
            bounds is not None and bounds[0] == allocation.period_start
            and allocation.expires_at <= bounds[1]
        )
    return True


def renew_workspace_allowance(target, *, workspace_id, expected_target_id):
    """Settle old grants and provision the next eligible paid version.

    Only an already bound fleet scope can use renewal. New projects require
    initial ownership preparation. Free successors require one eligible project.
    """
    workspace_id, expected = UUID(str(workspace_id)), UUID(str(expected_target_id))
    if _target_identity(target) != expected:
        raise GoEscrowConflict("Go target identity does not match.")
    now = timezone.now().astimezone(UTC)
    allocations = WorkspaceGoAllocation.objects.filter(workspace_id=workspace_id)
    expired = allocations.filter(consumed__isnull=True, expires_at__lte=now).order_by("epoch")
    for allocation in expired:
        if allocation.target_id != expected:
            raise GoEscrowConflict("An expired reservation belongs to another target.")
        seal_and_reconcile(target, workspace_id=workspace_id, allocation_id=allocation.pk)
    previous = allocations.filter(
        consumed__isnull=False, month__lte=now.date().replace(day=1),
    ).order_by("-epoch").first()
    if previous is None or previous.target_id != expected:
        raise GoEscrowConflict("Renewal requires a previously bound workspace.")
    scope = set(Project.objects.filter(
        account_id=workspace_id, is_active=True, account__is_active=True,
    ).values_list("pk", flat=True))
    if not scope or not retained_scope_matches(workspace_id, scope, previous.project_ids):
        raise GoEscrowConflict("Workspace project scope changed; prepare new ownership first.")
    with target.transaction(), target.cursor() as cursor:
        cursor.execute(
            """SELECT project_id FROM hookstride_data.workspace_intake_projects
               WHERE workspace_id = %s AND project_id = ANY(%s)""",
            (workspace_id, sorted(scope)),
        )
        if {row[0] for row in cursor} != scope:
            raise GoEscrowConflict("Renewal requires the existing target project bindings.")
    if active_paid_subscriptions(workspace_id).exists():
        allocation = reserve_remaining_paid(
            workspace_id=workspace_id, target_id=expected, allow_successor=True,
        )
    else:
        allocation = reserve_remaining_free(
            workspace_id=workspace_id, target_id=expected, allow_successor=True,
        )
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
        if allocation.refund_seal_requested_at is not None:
            raise GoEscrowConflict("The allocation is awaiting a refund seal.")
        if allocation.consumed is not None:
            raise GoEscrowConflict("The allocation has already settled.")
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
    predecessors = {
        row.pk: row for row in WorkspaceGoAllocation.objects.filter(
            workspace_id=allocation.workspace_id, month=allocation.month,
            epoch__lt=allocation.epoch,
        )
    }
    # A source settlement alone is not enough if the target's historical
    # rows have changed or a different grant has appeared under this month.
    cursor.execute(
        """SELECT allocation_id, allocation_epoch, allocated, expires_at, sealed_at, consumed
           FROM hookstride_data.workspace_intake_grants
           WHERE workspace_id=%s AND month=%s ORDER BY grant_row_id FOR UPDATE""",
        (allocation.workspace_id, allocation.month),
    )
    seen = set()
    for row in cursor.fetchall():
        if row[0] == allocation.pk:
            continue
        previous = predecessors.get(row[0])
        if (
            previous is None or previous.target_id != allocation.target_id
            or previous.consumed is None or row[4] is None or row[5] != previous.consumed
        ):
            raise GoEscrowConflict("The target already has a different grant for the month.")
        _validate_grant_identity(previous, row[:4], allow_flex_lag=True)
        seen.add(previous.pk)
    if seen != set(predecessors):
        raise GoEscrowConflict("A settled predecessor grant is missing from the target.")
    successor = bool(predecessors)
    cursor.execute(
        """INSERT INTO hookstride_data.workspace_intake_grants
           (workspace_id, month, allocation_id, allocation_epoch, allocated, expires_at,
            sealed_at, admission_ready)
           VALUES (%s, %s, %s, %s, %s, %s, CASE WHEN %s THEN clock_timestamp() END, %s)
           ON CONFLICT DO NOTHING""",
        (
            allocation.workspace_id, allocation.month, allocation.pk, allocation.epoch,
            allocation.units, allocation.expires_at, seal, not successor,
        ),
    )
    cursor.execute(
        """SELECT allocation_id, allocation_epoch, allocated, expires_at, sealed_at, consumed,
                  expires_at <= clock_timestamp()
           FROM hookstride_data.workspace_intake_grants
           WHERE workspace_id = %s AND month = %s AND allocation_id = %s FOR UPDATE""",
        (allocation.workspace_id, allocation.month, allocation.pk),
    )
    row = cursor.fetchone()
    if row is None:
        raise GoEscrowConflict("The target already has a different grant for the month.")
    identity, epoch, units, expiry, sealed, consumed, expired = row
    _validate_grant_identity(allocation, (identity, epoch, units, expiry), allow_flex_lag=seal)
    return sealed, consumed, expired


def _fleet_flex_allocation(allocation):
    return (
        allocation.source == WorkspaceGoAllocation.Source.FLEX
        and allocation.target_id is not None
        and is_fleet_allocation(allocation)
    )


def _validate_grant_identity(allocation, identity, *, allow_flex_lag=False):
    if identity == (allocation.pk, allocation.epoch, allocation.units, allocation.expires_at):
        return
    grant_id, epoch, units, expiry = identity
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
            if not retained_scope_matches(workspace_id, scope, allocation.project_ids):
                raise GoEscrowConflict("The Flex workspace scope changed.")
            cursor.execute(
                """SELECT allocation_id, allocation_epoch, allocated, expires_at, sealed_at,
                          expires_at <= clock_timestamp()
                   FROM hookstride_data.workspace_intake_grants
                   WHERE workspace_id = %s AND month = %s AND allocation_id = %s FOR UPDATE""",
                (allocation.workspace_id, allocation.month, allocation.pk),
            )
            row = cursor.fetchone()
            if row is None or row[4] is not None or row[5]:
                raise GoEscrowConflict("The Flex grant is no longer open.")
            _validate_grant_identity(allocation, row[:4], allow_flex_lag=True)
            available, period_start, expiry = _paid_balance(subscription, now)
            if (period_start, expiry) != (allocation.period_start, allocation.expires_at):
                raise GoEscrowConflict("The Flex grant window changed.")
            if available:
                if allocation.units + available >= 2**63:
                    raise GoEscrowConflict("Flex allowance exceeds the metering limit.")
                allocation.units += available
                allocation.save(update_fields=["units"])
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


def _settled_usage_baseline(rows):
    """Sum immutable predecessor deltas, never live reservations or snapshots."""
    baseline = {}
    for consumed, usage in rows:
        if consumed is None or (usage is None and consumed != 0):
            raise GoEscrowConflict("A predecessor grant must be fully settled.")
        usage = usage or {}
        if (
            not isinstance(usage, dict)
            or any(type(count) is not int or count < 0 for count in usage.values())
            or sum(usage.values()) != consumed
        ):
            raise GoEscrowConflict("A predecessor grant has inconsistent consumption.")
        for project_id, count in usage.items():
            baseline[project_id] = baseline.get(project_id, 0) + count
    return baseline


def _prior_month_usage(allocation):
    """Prior settled versions in this UTC month."""
    rows = WorkspaceGoAllocation.objects.filter(
        workspace_id=allocation.workspace_id, month=allocation.month,
        epoch__lt=allocation.epoch,
    ).order_by("epoch").values_list("consumed", "project_usage")
    return _settled_usage_baseline(rows)


def _grant_usage_delta(cumulative, baseline):
    """Convert cumulative project/month counters into grant-local consumption."""
    if any(cumulative.get(pk, 0) < count for pk, count in baseline.items()):
        raise GoEscrowConflict("Target cumulative project usage is below its settled baseline.")
    return {
        pk: count - baseline.get(pk, 0) for pk, count in cumulative.items()
        if count > baseline.get(pk, 0)
    }


def _usage_matches_grant(allocation, consumed, usage):
    return (
        0 <= consumed <= allocation.units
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
               WHERE p.id = ANY(%s) ORDER BY p.id FOR UPDATE OF p""",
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


def _seal_target_grant(cursor, allocation):
    """Seal while holding the target workspace lock and capture the final counters."""
    _, consumed, _ = _target_grant(cursor, allocation, seal=True)
    cursor.execute(
        """UPDATE hookstride_data.workspace_intake_grants SET sealed_at = clock_timestamp()
           WHERE allocation_id = %s AND allocation_epoch = %s AND sealed_at IS NULL""",
        (allocation.pk, allocation.epoch),
    )
    usage = _target_usage(cursor, allocation.workspace_id, allocation.month)
    observed_at = cursor.execute("SELECT statement_timestamp()").fetchone()[0]
    return consumed, usage, observed_at


def _settle_sealed_snapshot(allocation, consumed, usage, observed_at):
    usage = _grant_usage_delta(usage, _prior_month_usage(allocation))
    if not _usage_matches_grant(allocation, consumed, usage):
        raise GoEscrowConflict("Target is sealed but consumption does not match project counters.")
    return _settle(
        allocation.workspace_id, allocation.pk, consumed, usage, observed_at=observed_at,
    )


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
        consumed, usage, observed_at = _seal_target_grant(cursor, allocation)
    # Never roll back a committed target seal when source accounting needs review.
    return _settle_sealed_snapshot(allocation, consumed, usage, observed_at)


def settle_stale_fleet_grants(target, *, workspace_id, expected_target_id):
    """Stop expired, refunded or superseded automatic grants before a refresh.

    A same-month replacement needs a versioned ledger; this function only
    fences and settles the old allowance. It never reopens a sealed grant.
    """
    expected = UUID(str(expected_target_id))
    if _target_identity(target) != expected:
        raise GoEscrowConflict("Go target identity does not match.")
    candidates = list(WorkspaceGoAllocation.objects.filter(
        workspace_id=workspace_id, target_id=expected, consumed__isnull=True,
    ).order_by("epoch").values_list("pk", flat=True))
    for allocation_id in candidates:
        with target.transaction(), target.cursor() as cursor:
            _lock_target_workspace(cursor, workspace_id)
            with transaction.atomic(durable=True):
                lock_workspace(workspace_id, require_active=True)
                allocation = _read_allocation(workspace_id, allocation_id)
                if allocation.consumed is not None:
                    continue
                if allocation.target_id != expected or not is_fleet_allocation(allocation):
                    raise GoEscrowConflict("Existing allocation requires explicit reconciliation.")
                now = timezone.now().astimezone(UTC)
                # Free entitlement needs an active project to resolve its limit.
                # Archiving the final project is not a plan transition. Its Go
                # authority has already been retired by the fleet reconciler;
                # keep the grant for a possible replacement in this month.
                idle_free = (
                    allocation.source == WorkspaceGoAllocation.Source.FREE
                    and not Project.objects.filter(
                        account_id=workspace_id, is_active=True,
                    ).exists()
                    and not active_paid_subscriptions(workspace_id, now=now).exists()
                )
                stale = (
                    allocation.expires_at <= now
                    or allocation.refund_seal_requested_at is not None
                    or (not idle_free and not allocation_plan_current(allocation, now))
                )
                if not stale:
                    # If a previous seal committed but source settlement did
                    # not, complete that settlement even if the plan changed back.
                    cursor.execute(
                        """SELECT sealed_at FROM hookstride_data.workspace_intake_grants
                           WHERE allocation_id=%s AND allocation_epoch=%s FOR UPDATE""",
                        (allocation.pk, allocation.epoch),
                    )
                    row = cursor.fetchone()
                    stale = bool(row and row[0] is not None)
                if not stale:
                    continue
                consumed, usage, observed_at = _seal_target_grant(cursor, allocation)
        _settle_sealed_snapshot(allocation, consumed, usage, observed_at)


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
               WHERE workspace_id = %s AND month = %s AND allocation_id = %s""",
            (allocation.workspace_id, allocation.month, allocation.pk),
        ).fetchone()
        if row is None or row[4] is not None:
            raise GoEscrowConflict("The target grant must exist and be unsealed to observe usage.")
        _validate_grant_identity(allocation, row[:4])
        consumed, observed_at = row[5:]
        usage = _target_usage(cursor, allocation.workspace_id, allocation.month)
    usage = _grant_usage_delta(usage, _prior_month_usage(allocation))
    if not _usage_matches_grant(allocation, consumed, usage):
        raise GoEscrowConflict("Target consumption does not match project counters.")
    return _publish_open_usage(allocation.workspace_id, allocation_id, consumed, usage, observed_at)


@transaction.atomic(durable=True)
def _publish_open_usage(workspace_id, allocation_id, consumed, usage, observed_at):
    lock_workspace(workspace_id)
    allocation = _read_allocation(workspace_id, allocation_id)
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
    baseline = _prior_month_usage(allocation)
    for project_id, accepted in usage.items():
        if accepted == (allocation.project_usage or {}).get(project_id):
            continue
        row, _ = UsageMonthly.objects.get_or_create(
            project_id=project_id, period_start=allocation.month,
        )
        row.go_events_ingested = baseline.get(project_id, 0) + accepted
        row.save(update_fields=["go_events_ingested", "updated_at"])


@transaction.atomic(durable=True)
def _settle(workspace_id, allocation_id, consumed, usage, *, observed_at=None):
    lock_workspace(workspace_id)
    allocation = _read_allocation(workspace_id, allocation_id)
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
