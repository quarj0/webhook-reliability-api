"""Read allocation balances while holding the workspace lock for mutations."""

from django.db.models import BigIntegerField, Case, Exists, F, OuterRef, Q, Sum, When
from django.db.models.functions import Coalesce

from apps.controlplane.models import BillingRefund

from .models import WorkspaceGoAllocation


def refunds_requiring_review():
    return BillingRefund.objects.filter(
        status=BillingRefund.Status.PROCESSED, requires_review=True, entitlement_adjusted=False,
    )


def _held_units():
    disputed = refunds_requiring_review().filter(
        billing_record__subscription__project__account_id=OuterRef("workspace_id"),
        billing_record__occurred_at__lt=OuterRef("expires_at"),
    )
    return Case(
        When(consumed__isnull=True, then=F("units")),
        When(
            Q(refund_seal_requested_at__isnull=False) & Exists(disputed),
            then=F("units") - F("consumed"),
        ),
        default=0,
        output_field=BigIntegerField(),
    )


def outstanding_flex_credits(subscription_id):
    return WorkspaceGoAllocation.objects.filter(
        subscription_id=subscription_id, source=WorkspaceGoAllocation.Source.FLEX,
    ).filter(
        Q(consumed__isnull=True) | Q(refund_seal_requested_at__isnull=False),
    ).aggregate(units=Sum(_held_units(), default=0))["units"]


def team_escrow(subscription_id, start):
    observed = Coalesce("observed_consumed", 0, output_field=BigIntegerField())
    return WorkspaceGoAllocation.objects.filter(
        subscription_id=subscription_id, source=WorkspaceGoAllocation.Source.TEAM,
        period_start=start,
    ).aggregate(
        held=Sum(_held_units() - observed, default=0),
        spent=Sum(Coalesce("consumed", "observed_consumed") - F("free_consumed"), default=0),
    )


def calendar_team_escrow(subscription_ids, month):
    """Deduct pre-existing Go grants in the calendar month they can spend in."""
    observed = Coalesce("observed_consumed", 0, output_field=BigIntegerField())
    balances = WorkspaceGoAllocation.objects.filter(
        subscription_id__in=subscription_ids,
        source=WorkspaceGoAllocation.Source.TEAM,
        month=month,
    ).aggregate(
        held=Sum(_held_units() - observed, default=0),
        spent=Sum(Coalesce("consumed", "observed_consumed") - F("free_consumed"), default=0),
    )
    return balances["held"] + balances["spent"]


def escrow_requires_refund_review(workspace_id, purchase_at):
    return WorkspaceGoAllocation.objects.filter(workspace_id=workspace_id).exclude(
        source=WorkspaceGoAllocation.Source.FREE,
    ).filter(
        Q(consumed__isnull=True) | Q(consumed__gt=0, expires_at__gt=purchase_at)
    ).exists()


def request_refund_seal(workspace_id, purchase_at, now):
    """Queue a fence in the provider refund transaction under the workspace lock."""
    WorkspaceGoAllocation.objects.filter(
        workspace_id=workspace_id,
        expires_at__gt=purchase_at,
        consumed__isnull=True,
        refund_seal_requested_at__isnull=True,
    ).exclude(source=WorkspaceGoAllocation.Source.FREE).update(refund_seal_requested_at=now)


def free_calendar_escrow(workspace_id, month, *, held=True):
    """Count the Free grant once, not again through reconciled monthly usage."""
    allocations = WorkspaceGoAllocation.objects.filter(
        workspace_id=workspace_id, month=month, source=WorkspaceGoAllocation.Source.FREE,
    )
    observed = Coalesce("consumed", "observed_consumed", 0, output_field=BigIntegerField())
    units = Coalesce("consumed", "units") if held else observed
    return allocations.aggregate(total=Sum(units, default=0))["total"]
