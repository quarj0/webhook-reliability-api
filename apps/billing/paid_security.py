"""Exact standard-plan security entitlement; never manufacture custom agreements."""

from datetime import UTC, datetime

from django.db.models import Case, F, Q, Value, When
from django.utils import timezone

from apps.controlplane.models import ProjectSubscription
from apps.webhooks.models import Project

# Custom uses the independently approved WorkspaceEnterpriseContract authority.
PAID_SECURITY_FEATURE_PLANS = {
    "mtls": frozenset({"flex", "team"}),
    "saml_sso": frozenset({"team"}),
}


def paid_security_subscriptions(account_id, plans, *, now=None, subscription_id=None):
    """Resolve uninterrupted paid authority for an exact active workspace.

    An undated direct Team row is not proof of a current paid period.
    Explicit operator-managed manual Team plans remain compatible. Active Flex
    packs can carry unused credits forward; archived paying projects retain
    their workspace purchase (the actual target is always authorized separately);
    an explicit expiry (if present) is honored. Missing epoch fails closed.
    """
    now = now or timezone.now()
    query = ProjectSubscription.objects.filter(
        project__account_id=account_id,
        project__account__is_active=True,
        project__environment=Project.Environment.PRODUCTION,
        provider__in=[ProjectSubscription.Provider.DIRECT, ProjectSubscription.Provider.MANUAL],
        status=ProjectSubscription.Status.ACTIVE,
        plan_code__in=set(plans) & {"team", "flex"},
        security_authority__isnull=False,
    ).filter(
        Q(current_period_end__gt=now)
        | Q(plan_code="flex", current_period_end__isnull=True)
        | Q(plan_code="team", provider="manual", current_period_end__isnull=True),
    )
    if subscription_id is not None:
        query = query.filter(pk=subscription_id)
    return query.annotate(
        security_entitlement_epoch=F("security_authority__epoch"),
    ).order_by(
        Case(When(plan_code="team", then=Value(0)), default=Value(1)),
        "-current_period_end",
        "pk",
    )


def paid_security_subscription(account_id, plans, *, now=None, subscription_id=None):
    return paid_security_subscriptions(
        account_id, plans, now=now, subscription_id=subscription_id,
    ).first()


def paid_security_entitlement(account_id, feature, *, now=None):
    return paid_security_subscription(
        account_id, PAID_SECURITY_FEATURE_PLANS.get(feature, ()), now=now,
    )


def paid_security_deadline(subscription, *, now=None):
    """Deadline for an already validated live subscription.

    Flex without a preset end rolls forward; callers must still bound derived
    tokens/projections and check current authority every time it is used.
    """
    return subscription.current_period_end or datetime.max.replace(tzinfo=UTC)
