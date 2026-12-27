"""Exact SAML authority; Team subscriptions and approved Custom agreements are distinct."""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from django.utils import timezone

from apps.billing.enterprise_contracts import contract_for_enterprise_feature
from apps.billing.paid_security import paid_security_deadline, paid_security_subscription


@dataclass(frozen=True)
class SAMLCommercialAuthority:
    valid_until: datetime
    enterprise_contract_id: UUID | None = None
    team_subscription_id: UUID | None = None
    team_subscription_epoch: UUID | None = None

    def binding(self):
        return {
            "enterprise_contract_id": self.enterprise_contract_id,
            "team_subscription_id": self.team_subscription_id,
            "team_subscription_epoch": self.team_subscription_epoch,
        }


def _custom(contract):
    return SAMLCommercialAuthority(contract.valid_until, enterprise_contract_id=contract.pk)


def _team(subscription, now):
    return SAMLCommercialAuthority(
        paid_security_deadline(subscription, now=now),
        team_subscription_id=subscription.pk,
        team_subscription_epoch=subscription.security_entitlement_epoch,
    )


def saml_contract(config, *, now=None):
    """Revalidate the *bound* authority, never fallback to a different paid plan.

    Existing login/discovery/session checks call this on every use. Keep the
    internal function name for compatibility; no standard plan fakes a contract.
    """
    if not config:
        return None
    now = now or timezone.now()
    if config.enterprise_contract_id:
        if config.team_subscription_id or config.team_subscription_epoch:
            return None
        contract = contract_for_enterprise_feature(config.account_id, "saml_sso", now=now)
        return (
            _custom(contract) if contract and contract.pk == config.enterprise_contract_id else None
        )
    if not (config.team_subscription_id and config.team_subscription_epoch):
        return None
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
        return _custom(contract)
    subscription = paid_security_subscription(account_id, {"team"}, now=now)
    return _team(subscription, now) if subscription else None
