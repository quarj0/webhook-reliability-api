"""Private source-side evidence for one workspace's Go allowance."""

from datetime import UTC
from uuid import UUID

from django.conf import settings
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.billing.models import WorkspaceGoAllocation
from apps.webhooks.models import Account, Project

from .go_diagnostics import HistoryUnavailable


def workspace_go_allowance(request):
    values = request.query_params.getlist("workspace")
    try:
        if len(values) != 1:
            raise ValueError
        workspace_id = UUID(values[0])
        if str(workspace_id) != values[0]:
            raise ValueError
    except (TypeError, ValueError):
        raise ValidationError({"workspace": "Specify one workspace UUID."}) from None
    workspace = get_object_or_404(Account.objects.only("id", "is_active"), pk=workspace_id)

    has_handoff = Q(django_admission_epoch__isnull=False)
    if pilot := settings.GO_DASHBOARD_PROJECT_ID:
        try:
            has_handoff |= Q(pk=UUID(pilot))
        except ValueError:
            raise HistoryUnavailable from None
    now = timezone.now().astimezone(UTC)
    month = now.date().replace(day=1)
    allocation = (
        WorkspaceGoAllocation.objects.filter(workspace_id=workspace.pk, month=month)
        .values(
            "id", "epoch", "source", "units", "target_id", "expires_at",
            "consumed", "observed_consumed", "usage_observed_at", "refund_seal_requested_at",
            "target_observed_units", "target_units_observed_at",
        )
        .first()
    )
    evidence = None
    if allocation:
        if allocation["consumed"] is not None:
            state = "settled"
        elif allocation["refund_seal_requested_at"] is not None:
            state = "seal_requested"
        elif allocation["expires_at"] <= now:
            state = "expired_unsettled"
        else:
            state = "reserved"
        evidence = {
            "id": str(allocation["id"]),
            "epoch": allocation["epoch"],
            "plan": allocation["source"],
            "state": state,
            "sourceReservedUnits": allocation["units"],
            "targetAssigned": allocation["target_id"] is not None,
            "expiresAt": allocation["expires_at"],
            "lastObservedConsumed": allocation["observed_consumed"],
            "usageObservedAt": allocation["usage_observed_at"],
            "finalConsumed": allocation["consumed"],
            "lastConfirmedPublication": {
                "units": allocation["target_observed_units"],
                "observedAt": allocation["target_units_observed_at"],
            } if allocation["target_observed_units"] is not None else None,
        }

    return {
        "scope": "workspace",
        "workspaceId": str(workspace.pk),
        "workspaceActive": workspace.is_active,
        "month": month.isoformat(),
        "goProjectRecorded": Project.objects.filter(
            has_handoff, account_id=workspace.pk, environment=Project.Environment.PRODUCTION,
        ).exists(),
        "source": "control_plane_reservation",
        "allocation": evidence,
        # Even confirmed historical capacity is not a live balance.
        "liveAvailableUnits": None,
        "liveQuotaConfirmed": False,
    }
