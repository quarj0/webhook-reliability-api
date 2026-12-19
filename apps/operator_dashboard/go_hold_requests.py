"""Queue only. No Go import, publisher credentials or endpoint mutation."""

from datetime import UTC, timedelta

from django.conf import settings
from django.utils import timezone
from rest_framework.response import Response

from apps.billing.models import WorkspaceGoAllocation

from .desk import audit
from .models import OpsGoDestinationHoldRequest, OpsRuntimeHoldChange

REQUEST_LIFETIME = timedelta(minutes=10)


def _receipt(intent):
    confirmed = intent.fence_confirmed_at is not None
    status = "fence_confirmed" if confirmed else (
        "unconfirmed" if timezone.now() >= intent.created_at + REQUEST_LIFETIME else "pending"
    )
    return Response({
        "id": str(intent.request_id),
        "workspaceId": str(intent.workspace_id),
        "projectId": str(intent.project_id),
        "destinationId": str(intent.destination_id),
        "action": "pause_destination",
        "status": status,
        "holdVersion": intent.fence_version,
        "fenceConfirmedAt": intent.fence_confirmed_at,
        "inFlightMayComplete": True,
        "applied": False,
        "runtime": "go",
        "recordedAt": intent.created_at,
    }, status=200 if confirmed else 202)


def queue_destination_hold(workspace, project, target, data, actor, reason):
    """Called only after exact workspace, project and destination row locks."""
    from .redesign_runtime_holds import HoldConflict

    if not settings.HOOKSTRIDE_OPS_GO_HOLD_REQUESTS_ENABLED:
        raise HoldConflict("Go hold requests are not configured.")
    if data["action"] != "pause_destination":
        raise HoldConflict("No confirmed Go hold is available to resume.")
    now = timezone.now().astimezone(UTC)
    allocation = WorkspaceGoAllocation.objects.filter(
        workspace=workspace, month=now.date().replace(day=1), consumed__isnull=True,
        refund_seal_requested_at__isnull=True, target_id__isnull=False, expires_at__gt=now,
    ).first()
    if (
        not workspace.is_active or not target.is_active or not project.django_admission_epoch
        or allocation is None or str(project.pk) not in allocation.project_ids
    ):
        raise HoldConflict("No current scoped Go allocation is available.")
    binding = {
        "workspace": workspace, "project": project, "destination": target,
        "allocation": allocation, "target_id": allocation.target_id,
        "handoff_epoch": project.django_admission_epoch, "allocation_epoch": allocation.epoch,
    }
    if OpsRuntimeHoldChange.objects.filter(
        workspace=workspace, request_id=data["requestId"],
    ).exists():
        raise HoldConflict("This request ID is already recorded for Django.")
    previous = OpsGoDestinationHoldRequest.objects.filter(
        workspace=workspace, request_id=data["requestId"],
    ).first()
    if previous:
        if (
            previous.project_id != project.pk or previous.destination_id != target.pk
            or previous.allocation_id != allocation.pk or previous.target_id != allocation.target_id
            or previous.handoff_epoch != project.django_admission_epoch
            or previous.allocation_epoch != allocation.epoch or previous.actor_id != actor.pk
            or previous.reason != reason
        ):
            raise HoldConflict("This request ID has already been used or the scope changed.")
        return _receipt(previous)
    if OpsGoDestinationHoldRequest.objects.filter(destination=target).exists():
        raise HoldConflict("A Go hold request is already pending for this destination.")
    intent = OpsGoDestinationHoldRequest.objects.create(
        **binding, request_id=data["requestId"], actor_id=actor.pk, reason=reason,
    )
    audit(actor, target, "delivery.destination.pause_requested")
    return _receipt(intent)
