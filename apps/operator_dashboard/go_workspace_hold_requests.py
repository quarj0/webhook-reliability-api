"""Record exact Go workspace hold intents; never mutate either runtime here."""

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

    operations = OpsGoWorkspaceHoldRequest.objects.filter(workspace=workspace)
    previous = operations.filter(request_id=data["requestId"]).first()
    action = data["action"]
    restore = action == OpsGoWorkspaceHoldRequest.Action.RESTORE
    if previous and (
        previous.action != action or previous.reason != reason or previous.actor_id != actor.pk
        or (restore and previous.expected_hold_version != data["holdVersion"])
    ):
        raise HoldConflict("This request ID is already in use.")
    if previous and previous.coordinated_at is not None:
        return _workspace_hold_receipt(previous)
    pending = operations.filter(coordinated_at__isnull=True).exclude(request_id=data["requestId"])
    if pending.exists():
        raise HoldConflict("An earlier workspace hold requires reconciliation.")

    latest = operations.filter(coordinated_at__isnull=False).order_by("-go_hold_version").first()
    current_version = latest.go_hold_version if latest else 0
    hold = DjangoDeliveryHold.objects.filter(workspace=workspace).first()
    if restore:
        if (
            not latest or latest.action != OpsGoWorkspaceHoldRequest.Action.SUSPEND
            or data["holdVersion"] != current_version or workspace.is_active
            or hold is None or hold.pk != latest.django_hold_id
            or latest.account_activation_revision != workspace.activation_revision
        ):
            raise HoldConflict("Refresh the workspace; its coordinated suspension changed.")
    elif not workspace.is_active or hold or (
        latest and latest.action != OpsGoWorkspaceHoldRequest.Action.RESTORE
    ):
        raise HoldConflict("Only an active workspace without a hold can be suspended.")

    now = timezone.now().astimezone(UTC)
    active = [p for p in projects if p.is_active]
    scope = sorted(str(p.pk) for p in active)
    handoffs = {p.django_admission_epoch for p in projects}
    allocation = WorkspaceGoAllocation.objects.select_for_update().filter(
        workspace=workspace, month=now.date().replace(day=1), target_id__isnull=False,
        consumed__isnull=True, refund_seal_requested_at__isnull=True, expires_at__gt=now,
    ).first()
    if (
        not 1 <= len(scope) <= 200 or len(handoffs) != 1 or None in handoffs
        or any(p.environment != Project.Environment.PRODUCTION for p in active)
        or allocation is None or not isinstance(allocation.project_ids, list)
        or not all(isinstance(pk, str) for pk in allocation.project_ids)
        or sorted(allocation.project_ids) != scope
    ):
        raise HoldConflict("No complete commissioned Go workspace scope is available.")

    handoff = next(iter(handoffs))
    for bound in (latest, previous):
        if bound and (
            bound.project_ids != scope or bound.target_id != allocation.target_id
            or bound.allocation_id != allocation.pk or bound.allocation_epoch != allocation.epoch
            or bound.handoff_epoch != handoff
        ):
            raise HoldConflict("The workspace authority changed; reconciliation is required.")
    if previous:
        if previous.expected_hold_version != current_version:
            raise HoldConflict("The workspace hold version changed.")
        return _workspace_hold_receipt(previous)

    if (
        OpsGoDestinationHoldRequest.objects.filter(
            workspace=workspace, request_id=data["requestId"],
        ).exists()
        or OpsRuntimeHoldChange.objects.filter(
            workspace=workspace, request_id=data["requestId"],
        ).exists()
    ):
        raise HoldConflict("This request ID is already in use.")

    intent = OpsGoWorkspaceHoldRequest.objects.create(
        workspace=workspace, allocation=allocation, target_id=allocation.target_id,
        handoff_epoch=handoff, allocation_epoch=allocation.epoch, project_ids=scope,
        request_id=data["requestId"], actor_id=actor.pk, reason=reason,
        action=action, expected_hold_version=current_version,
    )
    audit(actor, workspace, "workspace.restore_requested" if restore
          else "workspace.suspension_requested")
    return _workspace_hold_receipt(intent)


def _workspace_hold_receipt(intent):
    coordinated = intent.coordinated_at is not None
    if coordinated:
        status = ("fences_released" if intent.action == OpsGoWorkspaceHoldRequest.Action.RESTORE
                  else "fences_confirmed")
    else:
        expired = timezone.now() >= intent.created_at + REQUEST_LIFETIME
        status = "unconfirmed" if expired else "pending"
    return Response({
        "id": str(intent.request_id),
        "workspaceId": str(intent.workspace_id),
        "action": intent.action,
        "status": status,
        "holdVersion": intent.go_hold_version,
        "goFencedAt": intent.go_fenced_at,
        "coordinatedAt": intent.coordinated_at,
        # Neither a historical receipt nor two database fences attest to the fleet.
        "applied": False,
        "runtime": "cross_runtime",
        "inFlightMayComplete": True,
        "recordedAt": intent.created_at,
    }, status=200 if coordinated else 202)
