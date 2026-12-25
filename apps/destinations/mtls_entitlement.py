"""Live workspace-plan authority, separate from per-project TLS configuration."""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from django.db.models import Q
from django.utils import timezone

from apps.billing.enterprise_contracts import contract_for_enterprise_feature
from apps.billing.paid_security import (
    PAID_SECURITY_FEATURE_PLANS,
    paid_security_deadline,
    paid_security_subscriptions,
)
from apps.webhooks.models import Project

MTLS_PAID_PLANS = PAID_SECURITY_FEATURE_PLANS["mtls"]


@dataclass(frozen=True)
class PaidMTLSAuthority:
    workspace_id: UUID
    subscription_id: UUID
    epoch: UUID
    valid_until: datetime


def mtls_authorities(project, *, now=None):
    """Return current canonical grants, not operator or runtime enrollment flags."""
    now = now or timezone.now()
    if (
        not project.is_active
        or project.environment != Project.Environment.PRODUCTION
        or not Project.objects.filter(
            pk=project.pk,
            account_id=project.account_id,
            environment=Project.Environment.PRODUCTION,
            is_active=True,
            account__is_active=True,
        ).exists()
    ):
        return ()
    enterprise = contract_for_enterprise_feature(project.account_id, "mtls", now=now)
    paid = (
        PaidMTLSAuthority(project.account_id, row.pk, row.security_entitlement_epoch, deadline)
        for row in paid_security_subscriptions(project.account_id, MTLS_PAID_PLANS, now=now)
        if (deadline := paid_security_deadline(row, now=now)) is not None
    )
    return (*((enterprise,) if enterprise else ()), *paid)


def binding_fields(authority):
    if isinstance(authority, PaidMTLSAuthority):
        return {
            "enterprise_contract_id": None,
            "paid_subscription_id": authority.subscription_id,
            "paid_security_epoch": authority.epoch,
        }
    return {
        "enterprise_contract_id": authority.pk,
        "paid_subscription_id": None,
        "paid_security_epoch": None,
    }


def bound_to_authority(credential, authority):
    return all(
        getattr(credential, name) == value for name, value in binding_fields(authority).items()
    )


def authority_filter(authorities):
    predicate = Q(pk__in=[])
    for authority in authorities:
        predicate |= Q(**binding_fields(authority))
    return predicate


def mtls_contract(project, *, now=None, credential=None, authorities=None):
    """Select an existing binding exactly, or a canonical authority for new issuance.

    A second purchase or a replacement contract cannot silently resurrect a
    credential tied to a previous plan epoch, nor invalidate an independently
    current binding merely by taking priority for new credentials.
    """
    if authorities is None:
        authorities = mtls_authorities(project, now=now)
    eligible = (a for a in authorities if a.workspace_id == project.account_id)
    if credential is not None:
        return next((a for a in eligible if bound_to_authority(credential, a)), None)
    return next(eligible, None)
