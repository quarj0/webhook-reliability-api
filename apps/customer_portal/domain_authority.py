"""Bind a custom hostname to current, uninterrupted commercial authority."""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from django.utils import timezone

from apps.billing.enterprise_contracts import active_enterprise_contract
from apps.billing.paid_security import paid_security_subscriptions
from apps.webhooks.models import Account

from .domain_models import PortalDomain, PortalDomainHostingEntitlement


@dataclass(frozen=True)
class DomainAuthority:
    kind: str
    id: UUID
    epoch: UUID | None = None
    addon_id: UUID | None = None
    addon_until: datetime | None = None

    def fields(self):
        return {
            "authority_kind": self.kind,
            "authority_id": self.id,
            "authority_epoch": self.epoch,
            "addon_id": self.addon_id,
            "addon_until": self.addon_until,
        }


def domain_authority(workspace_id, *, now=None, bound=None):
    now = now or timezone.now()
    if workspace_id is None or not Account.objects.filter(pk=workspace_id, is_active=True).exists():
        return None

    # Custom uses the actual approved agreement, not an inferred resource plan.
    contract = active_enterprise_contract(workspace_id, now=now)
    if contract and (
        bound is None
        or (
            bound.authority_kind == PortalDomain.Authority.CUSTOM
            and bound.authority_id == contract.pk
        )
    ):
        return DomainAuthority(PortalDomain.Authority.CUSTOM, contract.pk)

    # Team and Flex use the shared uninterrupted subscription generation.
    # In particular expired Flex and undated direct Team rows are not authority.
    for plan, kind in (
        ("team", PortalDomain.Authority.TEAM),
        ("flex", PortalDomain.Authority.FLEX),
    ):
        if bound is not None and bound.authority_kind != kind:
            continue
        rows = paid_security_subscriptions(
            workspace_id,
            (plan,),
            now=now,
            subscription_id=bound.authority_id if bound is not None else None,
        )
        for row in rows:
            epoch = row.security_entitlement_epoch
            if bound is not None and epoch != bound.authority_epoch:
                continue
            if plan == "team":
                return DomainAuthority(kind, row.pk, epoch)
            add_ons = PortalDomainHostingEntitlement.objects.filter(
                workspace_id=workspace_id,
                approved_at__lte=now,
                valid_from__lte=now,
                valid_until__gt=now,
                revoked_at__isnull=True,
            )
            if bound is not None:
                # New periods do not silently revive an expired custom host.
                # A future approved renewal integration must preserve an
                # uninterrupted authority before the previous date elapses.
                if bound.addon_until is None or bound.addon_until <= now:
                    continue
                add_ons = add_ons.filter(pk=bound.addon_id)
            addon = add_ons.order_by("-valid_until", "pk").first()
            if addon:
                return DomainAuthority(kind, row.pk, epoch, addon.pk, addon.valid_until)
    return None
