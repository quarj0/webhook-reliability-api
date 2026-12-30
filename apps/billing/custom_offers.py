"""Custom commercial terms use the existing fixed-period funding ledger."""
from django.utils import timezone

from apps.controlplane.models import WorkspaceAuditEvent

from .models import CustomOffer, WorkspaceEnterpriseContract
from .renewal import _unresolved_event_payment_records, _workspace_team_renewals
from .workspace_entitlements import active_paid_subscriptions


def terms(offer):
    return {
        "version": offer.version, "id": str(offer.pk), "event_units": offer.event_units,
        "project_limit": offer.project_limit, "retention_days": offer.retention_days,
        "usd_cents": offer.usd_cents, "period_days": 30,
    }


def available(project):
    return CustomOffer.objects.filter(
        project=project, project__environment="production", project__is_active=True,
        project__account__is_active=True, version=1, expires_at__gt=timezone.now(),
        reserved_quote__isnull=True, contract__isnull=True, usd_cents__gte=10_000,
        project_limit__range=(10, 50), retention_days__range=(7, 360),
        event_units__range=(1_000_000, 10_000_000),
    )


def can_start(project, *, settling=None):
    if (project.environment != "production" or not project.is_active
            or not project.account.is_active):
        return False
    workspace = project.account_id
    pending = _unresolved_event_payment_records().filter(
        subscription__project__account_id=workspace,
    )
    if settling is not None:
        pending = pending.exclude(pk=settling.pk)
    return not (
        pending.exists() or _workspace_team_renewals(workspace).exists()
        or active_paid_subscriptions(workspace).exists()
        or WorkspaceEnterpriseContract.objects.filter(
            workspace_id=workspace, status="approved", valid_until__gt=timezone.now(),
        ).exists()
    )


def activate(offer, subscription, start):
    workspace = subscription.project.account_id
    WorkspaceEnterpriseContract.objects.filter(
        workspace_id=workspace, status="approved", valid_until__lte=start,
    ).update(status="superseded", status_changed_at=start)
    offer.contract = WorkspaceEnterpriseContract.objects.create(
        workspace_id=workspace, reference=f"custom-checkout:{offer.pk}",
        project_limit=offer.project_limit, retention_days=offer.retention_days,
        valid_from=start, valid_until=subscription.current_period_end,
    )
    offer.save(update_fields=["contract"])
    WorkspaceAuditEvent.objects.create(
        account_id=workspace, action="billing.enterprise_contract.approved",
        subject=str(offer.contract_id), metadata=terms(offer),
    )


def configured_offer(project, selection):
    """Reprice supported configurations on the server, independent of the preview."""
    from datetime import timedelta
    from uuid import uuid4

    from rest_framework.exceptions import ValidationError

    from .continuity_pricing import ENTERPRISE_BASE_CENTS, planning_quote

    if (set(selection) != {"event_units", "workspace_projects", "retention_days",
                           "delivery_capacity_per_second"}
            or any(type(v) is not int for v in selection.values())
            or selection["delivery_capacity_per_second"] != 50
            or not 1_000_000 <= selection["event_units"] <= 10_000_000
            or selection["event_units"] % 100_000):
        raise ValidationError("This configuration requires commercial review.")
    try:
        priced = planning_quote("custom", **selection)
    except ValueError as exc:
        raise ValidationError("Unsupported Custom configuration.") from exc
    return CustomOffer(
        project=project, reference=f"catalog:{uuid4()}",
        expires_at=timezone.now() + timedelta(minutes=10),
        usd_cents=max(ENTERPRISE_BASE_CENTS, priced["amount_cents"]),
        event_units=priced["event_units"], project_limit=priced["workspace_projects"],
        retention_days=priced["retention_days"],
    )
