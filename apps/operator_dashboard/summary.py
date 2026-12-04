"""Aggregate production records without returning tenant-level data."""

from datetime import UTC, datetime, time, timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db.models import Count, Exists, Min, OuterRef, Q, Sum
from django.db.models.functions import Coalesce, TruncDate

from apps.controlplane.models import (
    AccountMembership,
    BillingRecord,
    BillingRefund,
    ProjectSubscription,
)
from apps.support.models import SupportTicket
from apps.webhooks.models import Account, Event, Project


def growth(start, now, events, excluded) -> dict:
    internal_member = AccountMembership.objects.filter(
        user_id=OuterRef("pk"), account_id__in=excluded
    )
    signups = (
        get_user_model()
        .objects.filter(date_joined__range=(start, now), is_staff=False)
        .exclude(Exists(internal_member))
        .count()
    )
    new = Account.objects.filter(created_at__range=(start, now)).exclude(pk__in=excluded)
    activated = new.filter(
        Exists(
            events.filter(
                status=Event.Status.DELIVERED, endpoint__project__account_id=OuterRef("pk")
            )
        )
    )
    return {
        "signups": signups,
        "new_workspaces": new.count(),
        "active_workspaces": events.values("endpoint__project__account_id")
        .order_by()
        .distinct()
        .count(),
        "activated_workspaces": activated.count(),
    }


def delivery(start, now, days, events) -> dict:
    delivered = Q(status=Event.Status.DELIVERED)
    failed = Q(status=Event.Status.FAILED)
    by_day = {
        row.pop("date"): row
        for row in events.values(date=TruncDate("created_at", tzinfo=UTC))
        .annotate(
            accepted=Count("pk"),
            delivered=Count("pk", filter=delivered),
            failed=Count("pk", filter=failed),
            recovered=Count("pk", filter=delivered & Q(attempt_count__gt=1)),
        )
        .order_by("date")
    }
    daily = []
    for index in range(days):
        day = start.date() + timedelta(days=index)
        daily.append(
            {
                "date": day.isoformat(),
                **by_day.get(day, dict(accepted=0, delivered=0, failed=0, recovered=0)),
            }
        )
    counts = {
        key: sum(row[key] for row in daily)
        for key in ("accepted", "delivered", "failed", "recovered")
    }
    completed = counts["delivered"] + counts["failed"]

    # This is the Django queue only; include internal workspaces so a failing
    # Django canary remains visible even when excluded from product analytics.
    pending = Q(status=Event.Status.PENDING)
    due = pending & (Q(next_attempt_at__isnull=True) | Q(next_attempt_at__lte=now))
    delivering = Q(status=Event.Status.DELIVERING)
    queue = Event.objects.filter(pending | delivering).aggregate(
        due=Count("pk", filter=due),
        scheduled=Count("pk", filter=pending & ~due),
        delivering=Count("pk", filter=delivering),
        expired=Count(
            "pk",
            filter=delivering
            & (Q(delivery_lease_until__isnull=True) | Q(delivery_lease_until__lte=now)),
        ),
        oldest_due=Min(Coalesce("next_attempt_at", "created_at"), filter=due),
    )
    oldest = queue.pop("oldest_due")
    return {
        **counts,
        "waiting": counts["accepted"] - completed,
        "success_rate": round(counts["delivered"] / completed * 100, 2) if completed else None,
        "daily": daily,
        "queue": {
            **queue,
            "oldest_due_seconds": max(0, int((now - oldest).total_seconds())) if oldest else None,
        },
    }


def billing(start, now, excluded) -> dict:
    charges = BillingRecord.objects.filter(
        provider=BillingRecord.Provider.DIRECT,
        currency="GHS",
        status__in=(BillingRecord.Status.SUCCEEDED, BillingRecord.Status.REFUNDED),
        occurred_at__range=(start, now),
    ).exclude(subscription__project__account_id__in=excluded)
    refunds = BillingRefund.objects.filter(currency="GHS").exclude(
        billing_record__subscription__project__account_id__in=excluded
    )
    subscriptions = ProjectSubscription.objects.filter(
        project__is_active=True,
        project__account__is_active=True,
        provider=ProjectSubscription.Provider.DIRECT,
        status=ProjectSubscription.Status.ACTIVE,
    ).exclude(project__account_id__in=excluded)
    balances = subscriptions.filter(plan_code="flex").values_list(
        "metadata__flex_credits", flat=True
    )

    return {
        "charges_minor": charges.aggregate(value=Sum("amount_minor", default=0))["value"],
        "refunds_minor": refunds.filter(
            status=BillingRefund.Status.PROCESSED, updated_at__range=(start, now)
        ).aggregate(value=Sum("amount_minor", default=0))["value"],
        "refunds_for_review": refunds.filter(requires_review=True).count(),
        "team_expiring": subscriptions.filter(
            plan_code="team",
            current_period_end__gt=now,
            current_period_end__lte=now + timedelta(days=7),
        ).count(),
        "flex_remaining": sum(
            max(0, int(value))
            for value in balances.iterator()
            if type(value) is int
            or (
                isinstance(value, str)
                and value.isascii()
                and value.isdecimal()
                and len(value) <= 18
            )
        ),
    }


def customer_capacity(excluded) -> dict:
    """Current enabled resources, not activity during the selected period."""
    accounts = Account.objects.filter(is_active=True).exclude(pk__in=excluded)
    projects = Project.objects.filter(is_active=True, account__is_active=True).exclude(
        account_id__in=excluded
    )
    active_subscription = Q(subscription__status=ProjectSubscription.Status.ACTIVE)
    counts = projects.aggregate(
        active_projects=Count("pk"),
        free=Count("pk", filter=active_subscription & Q(subscription__plan_code="free")),
        flex=Count("pk", filter=active_subscription & Q(subscription__plan_code="flex")),
        team=Count("pk", filter=active_subscription & Q(subscription__plan_code="team")),
    )
    counts["other_or_unassigned"] = counts["active_projects"] - sum(
        counts[key] for key in ("free", "flex", "team")
    )
    return {"enabled_workspaces": accounts.count(), **counts}


def support() -> dict:
    outstanding = SupportTicket.objects.filter(
        status__in=(SupportTicket.Status.OPEN, SupportTicket.Status.IN_PROGRESS)
    )
    return outstanding.aggregate(
        open=Count("pk"),
        urgent=Count("pk", filter=Q(priority=SupportTicket.Priority.URGENT)),
    )


def snapshot(days, now) -> dict:
    now = now.astimezone(UTC)
    start = datetime.combine(now.date() - timedelta(days=days - 1), time.min, UTC)
    excluded = settings.HOOKSTRIDE_OPS_TEST_WORKSPACE_IDS
    events = Event.objects.filter(created_at__range=(start, now)).exclude(
        endpoint__project__account_id__in=excluded
    )
    return {
        "as_of": now.isoformat(),
        "start": start.isoformat(),
        "days": days,
        "test_workspaces_excluded": len(excluded),
        "retention_days": settings.WEBHOOK_EVENT_RETENTION_DAYS,
        "coverage": {
            "delivery_events": "django_only",
            "delivery_queue": "django_only",
            "workspace_event_activity": "django_only",
        },
        "growth": growth(start, now, events, excluded),
        "customer_capacity": customer_capacity(excluded),
        "delivery": delivery(start, now, days, events),
        "billing": billing(start, now, excluded),
        "support": support(),
    }
