"""Exact SAML authority; Team subscriptions and approved Custom agreements are distinct."""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from django.db import DatabaseError, connection, transaction
from django.utils import timezone

from apps.billing.enterprise_contracts import contract_for_enterprise_feature
from apps.billing.models import CustomWorkspacePeriod, EventPlanPurchase
from apps.billing.paid_security import paid_security_deadline, paid_security_subscription


@dataclass(frozen=True)
class SAMLCommercialAuthority:
    valid_until: datetime
    enterprise_contract_id: UUID | None = None
    team_subscription_id: UUID | None = None
    team_subscription_epoch: UUID | None = None
    versioned_team_purchase_id: UUID | None = None
    versioned_team_activation_digest: str | None = None

    def binding(self):
        return {
            "enterprise_contract_id": self.enterprise_contract_id,
            "team_subscription_id": self.team_subscription_id,
            "team_subscription_epoch": self.team_subscription_epoch,
            "versioned_team_purchase_id": self.versioned_team_purchase_id,
            "versioned_team_activation_digest": self.versioned_team_activation_digest,
        }


def _custom(contract):
    return SAMLCommercialAuthority(contract.valid_until, enterprise_contract_id=contract.pk)


def _team(subscription, now):
    return SAMLCommercialAuthority(
        paid_security_deadline(subscription, now=now),
        team_subscription_id=subscription.pk,
        team_subscription_epoch=subscription.security_entitlement_epoch,
    )


def _has_versioned_paid_history(account_id):
    return (
        EventPlanPurchase.objects.filter(
            workspace_id=account_id, activated_at__isnull=False,
        ).exists()
        or CustomWorkspacePeriod.objects.filter(
            workspace_id=account_id, starts_at__isnull=False,
        ).exists()
    )


def _versioned_commercial_authority(account_id, now):
    """Same-DB immutable paid authority, not a transient worker lease."""
    if connection.vendor != "postgresql":
        return None
    try:
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(
                "SELECT * FROM hookstride_data.versioned_saml_commercial_authority(%s)",
                (account_id,),
            )
            rows = cursor.fetchmany(2)
    except DatabaseError:
        return None
    if len(rows) != 1:
        return None
    kind, authority, activation_digest, deadline = rows[0]
    if deadline <= now or not activation_digest:
        return None
    if kind == "team":
        return SAMLCommercialAuthority(
            deadline, versioned_team_purchase_id=authority,
            versioned_team_activation_digest=activation_digest,
        )
    if kind == "custom":
        return SAMLCommercialAuthority(deadline, enterprise_contract_id=authority)
    return None


def _custom_contract_authority(contract, account_id, now):
    # Keep real written/manual Custom agreements unchanged. A self-service
    # contract is not independent authority: its exact verified paid period
    # and atomic target activation witness must still be current.
    self_service = contract.reference.startswith("self-service-custom:") or (
        CustomWorkspacePeriod.objects.filter(
            workspace_id=account_id, contract_id=contract.pk,
        ).exists()
    )
    if self_service:
        authority = _versioned_commercial_authority(account_id, now)
        if authority and authority.enterprise_contract_id == contract.pk:
            return authority
        return None
    return _custom(contract)


def saml_contract(config, *, now=None):
    """Revalidate the *bound* authority, never fallback to a different paid plan.

    Existing login/discovery/session checks call this on every use. Keep the
    internal function name for compatibility; no standard plan fakes a contract.
    """
    if not config:
        return None
    now = now or timezone.now()
    if config.enterprise_contract_id:
        if (
            config.team_subscription_id or config.team_subscription_epoch
            or config.versioned_team_purchase_id or config.versioned_team_activation_digest
        ):
            return None
        contract = contract_for_enterprise_feature(config.account_id, "saml_sso", now=now)
        return (
            _custom_contract_authority(contract, config.account_id, now)
            if contract and contract.pk == config.enterprise_contract_id else None
        )
    if config.versioned_team_purchase_id or config.versioned_team_activation_digest:
        if (
            config.team_subscription_id or config.team_subscription_epoch
            or not config.versioned_team_purchase_id
            or not config.versioned_team_activation_digest
        ):
            return None
        current = _versioned_commercial_authority(config.account_id, now)
        if (
            current and current.versioned_team_purchase_id == config.versioned_team_purchase_id
            and current.versioned_team_activation_digest == config.versioned_team_activation_digest
        ):
            return current
        return None
    if not (config.team_subscription_id and config.team_subscription_epoch):
        return None
    # A still-valid independently purchased legacy binding retains its exact
    # original epoch; it is never rebound automatically to another purchase.
    subscription = paid_security_subscription(
        config.account_id, {"team"}, subscription_id=config.team_subscription_id, now=now,
    )
    if (
        subscription is None
        or subscription.security_entitlement_epoch != config.team_subscription_epoch
    ):
        return None
    return _team(subscription, now)


def workspace_saml_authority(account_id, *, config=None, now=None):
    """Called only after owner/MFA and exact workspace locking.

    Prefer a still-current bound source so overlapping prepaid renewals or a
    second paid purchase never silently replace an existing pinned IdP trust.
    """
    now = now or timezone.now()
    if config is not None and config.account_id == account_id:
        current = saml_contract(config, now=now)
        if current:
            return current
    contract = contract_for_enterprise_feature(account_id, "saml_sso", now=now)
    if contract:
        return _custom_contract_authority(contract, account_id, now)
    if _has_versioned_paid_history(account_id):
        current = _versioned_commercial_authority(account_id, now)
        return current if current and current.versioned_team_purchase_id else None
    subscription = paid_security_subscription(account_id, {"team"}, now=now)
    return _team(subscription, now) if subscription else None
