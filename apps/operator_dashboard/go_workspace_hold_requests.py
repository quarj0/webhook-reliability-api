"""Record an exact Go workspace suspension intent; no live publisher or toggle."""

from datetime import UTC

from django.utils import timezone
from rest_framework.response import Response

from apps.billing.models import WorkspaceGoAllocation
from apps.webhooks.models import DjangoDeliveryHold, Project

from .desk import audit
from .go_hold_requests import REQUEST_LIFETIME
from .models import OpsGoDestinationHoldRequest, OpsGoWorkspaceHoldRequest, OpsRuntimeHoldChange


def queue_go_workspace_hold(workspace, projects, data, actor, reason):
    from .redesign_runtime_holds import HoldConflict

    previous = OpsGoWorkspaceHoldRequest.objects.filter(workspace=workspace).first()
    if data["action"] != "suspend_workspace":
        raise HoldConflict("Go workspace restore requires a separate reconciliation path.")
    if previous and previous.coordinated_at is not None:
        if (
            previous.request_id != data["requestId"] or previous.actor_id != actor.pk
            or previous.reason != reason
        ):
            raise HoldConflict("This workspace already has a coordinated suspension.")
        return _workspace_hold_receipt(previous)
    now = timezone.now().astimezone(UTC)
    # No implicit mixed-runtime partial suspension. Validate all active
    # projects against the same pinned allocation and commissioning epoch.
    active = [p for p in projects if p.is_active]
    scope = sorted(str(p.pk) for p in active)
    handoffs = {p.django_admission_epoch for p in active}
    allocation = WorkspaceGoAllocation.objects.select_for_update().filter(
        workspace=workspace, month=now.date().replace(day=1), target_id__isnull=False,
        consumed__isnull=True, refund_seal_requested_at__isnull=True, expires_at__gt=now,
    ).first()
    if (
        not workspace.is_active or not 1 <= len(scope) <= 200 or len(handoffs) != 1
        or None in handoffs or any(p.environment != Project.Environment.PRODUCTION for p in active)
        or allocation is None or not isinstance(allocation.project_ids, list)
        or not all(isinstance(pk, str) for pk in allocation.project_ids)
        or sorted(allocation.project_ids) != scope
        or DjangoDeliveryHold.objects.filter(workspace=workspace).exists()
    ):
        raise HoldConflict("No complete commissioned Go workspace scope is available.")

    if (
        OpsGoDestinationHoldRequest.objects.filter(
            workspace=workspace, request_id=data["requestId"],
        ).exists()
        or OpsRuntimeHoldChange.objects.filter(
            workspace=workspace, request_id=data["requestId"],
        ).exists()
    ):
        raise HoldConflict("This request ID is already in use.")

    handoff = next(iter(handoffs))
    intent = previous
    if intent is not None:
        if (
            intent.request_id != data["requestId"] or intent.reason != reason
            or intent.actor_id != actor.pk or intent.project_ids != scope
            or intent.target_id != allocation.target_id or intent.allocation_id != allocation.pk
            or intent.allocation_epoch != allocation.epoch or intent.handoff_epoch != handoff
        ):
            raise HoldConflict("An earlier workspace hold requires reconciliation.")
    else:
        intent = OpsGoWorkspaceHoldRequest.objects.create(
            workspace=workspace, allocation=allocation, target_id=allocation.target_id,
            handoff_epoch=handoff, allocation_epoch=allocation.epoch, project_ids=scope,
            request_id=data["requestId"], actor_id=actor.pk, reason=reason,
        )
        audit(actor, workspace, "workspace.suspension_requested")

    return _workspace_hold_receipt(intent)


def _workspace_hold_receipt(intent):
    coordinated = intent.coordinated_at is not None
    status = "fences_confirmed" if coordinated else (
        "unconfirmed" if timezone.now() >= intent.created_at + REQUEST_LIFETIME else "pending"
    )
    return Response({
        "id": str(intent.request_id),
        "workspaceId": str(intent.workspace_id),
        "action": "suspend_workspace",
        "status": status,
        "holdVersion": intent.go_hold_version,
        "goFencedAt": intent.go_fenced_at,
        "coordinatedAt": intent.coordinated_at,
        # A pair of durable fences is not an attestation of every Go worker.
        "applied": False,
        "runtime": "cross_runtime",
        "inFlightMayComplete": True,
        "recordedAt": intent.created_at,
    }, status=200 if coordinated else 202)
