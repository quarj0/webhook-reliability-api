"""Guarded Ops hold actions for an explicitly verified Django-only deployment."""

from django.conf import settings
from django.db import connection, transaction
from django.shortcuts import get_object_or_404
from rest_framework import serializers
from rest_framework.exceptions import APIException, ValidationError
from rest_framework.response import Response

from apps.support.api import safe_text
from apps.webhooks.models import Account, DjangoDeliveryHold, Endpoint, Project

from .desk import StaffOpsView, audit
from .go_hold_requests import queue_destination_hold
from .go_workspace_hold_requests import queue_go_workspace_hold
from .models import OpsGoDestinationHoldRequest, OpsGoWorkspaceHoldRequest, OpsRuntimeHoldChange
from .redesign_operations import _input, _supervisor


class RuntimeHoldUnavailable(APIException):
    status_code = 503
    default_detail = "This deployment has not enabled the Django-only hold controls."


class HoldConflict(APIException):
    status_code = 409
    default_detail = "The resource changed or cannot be controlled by this runtime."


class HoldInput(serializers.Serializer):
    workspaceId = serializers.UUIDField()
    requestId = serializers.UUIDField()
    reason = serializers.CharField(max_length=500)
    holdVersion = serializers.IntegerField(min_value=1, max_value=2**63 - 1, required=False)

    def validate(self, attrs):
        required = set(self.fields) - {"holdVersion"}
        if attrs["action"] in {"restore_workspace", "resume_destination"}:
            required.add("holdVersion")
        if set(self.initial_data) != required:
            raise ValidationError("Use the current hold version when restoring or resuming.")
        return attrs


class WorkspaceHoldInput(HoldInput):
    action = serializers.ChoiceField(choices=("suspend_workspace", "restore_workspace"))


class DestinationHoldInput(HoldInput):
    projectId = serializers.UUIDField()
    action = serializers.ChoiceField(choices=("pause_destination", "resume_destination"))


def _check_runtime(workspace):
    from .redesign_workspace_actions import _django_authoritative

    if not _django_authoritative(workspace):
        raise HoldConflict("The workspace needs Go-aware hold controls.")


def _check_available():
    if not settings.HOOKSTRIDE_OPS_DJANGO_HOLDS_ENABLED:
        raise RuntimeHoldUnavailable


def _receipt(change):
    return Response({
        "id": str(change.request_id),
        "workspaceId": str(change.workspace_id),
        "destinationId": str(change.destination_id) if change.destination_id else None,
        "action": change.action,
        "recordedAt": change.created_at,
        "holdVersion": change.hold_version,
        "runtime": "django",
        "inFlightMayComplete": True,
    })


def _previous(workspace, data, actor, reason, destination_id=None):
    previous = OpsRuntimeHoldChange.objects.filter(
        workspace=workspace, request_id=data["requestId"],
    ).first()
    if previous and (
        previous.action != data["action"] or previous.reason != reason
        or previous.actor_id != actor.pk or previous.destination_id != destination_id
        or data.get("holdVersion", previous.hold_version) != previous.hold_version
    ):
        raise HoldConflict("This request ID has already been used.")
    return previous


def _record(workspace, data, actor, reason, hold_version, destination=None):
    change = OpsRuntimeHoldChange.objects.create(
        workspace=workspace, request_id=data["requestId"],
        destination_id=destination.pk if destination else None, action=data["action"],
        reason=reason, actor_id=actor.pk, hold_version=hold_version,
    )
    action = {
        "suspend_workspace": "workspace.suspended",
        "restore_workspace": "workspace.restored",
        "pause_destination": "delivery.destination.paused",
        "resume_destination": "delivery.destination.resumed",
    }[data["action"]]
    audit(actor, destination or workspace, action)
    return _receipt(change)


def change_workspace_hold(request, slug):
    if not settings.HOOKSTRIDE_OPS_GO_WORKSPACE_HOLD_REQUESTS_ENABLED:
        _check_available()
    data = _input(WorkspaceHoldInput, request)
    reason = safe_text(data["reason"])
    with transaction.atomic():
        workspace = get_object_or_404(
            Account.objects.select_for_update(no_key=True), pk=data["workspaceId"], slug=slug,
        )
        projects = list(Project.objects.select_for_update(no_key=True).filter(
            account=workspace,
        ).order_by("pk"))
        if settings.HOOKSTRIDE_OPS_GO_WORKSPACE_HOLD_REQUESTS_ENABLED and any(
            p.django_admission_epoch is not None for p in projects
        ):
            return queue_go_workspace_hold(workspace, projects, data, request.user, reason)
        _check_available()
        if OpsGoWorkspaceHoldRequest.objects.filter(
            workspace=workspace, request_id=data["requestId"],
        ).exists():
            raise HoldConflict("This request ID is already recorded for a Go workspace hold.")
        if previous := _previous(workspace, data, request.user, reason):
            return _receipt(previous)
        _check_runtime(workspace)
        if connection.vendor == "postgresql":
            from .go_hold_publisher import HoldPublicationUnavailable
            from .go_workspace_hold_publisher import _require_activation_revision_guard

            try:
                _require_activation_revision_guard()
            except HoldPublicationUnavailable as exc:
                raise HoldConflict("Workspace activation revision guard is unavailable.") from exc
        hold = DjangoDeliveryHold.objects.filter(workspace=workspace).first()
        if data["action"] == "suspend_workspace":
            if not workspace.is_active or hold:
                raise HoldConflict("Only a currently active workspace can be suspended.")
            hold = DjangoDeliveryHold.objects.create(workspace=workspace)
            hold_version = hold.pk
            workspace.is_active = False
        else:
            if (
                workspace.is_active or not hold or hold.pk != data["holdVersion"]
                or hold.account_activation_revision is None
                or hold.account_activation_revision != workspace.activation_revision
            ):
                raise HoldConflict("Refresh the workspace before removing its Ops hold.")
            hold_version = hold.pk
            workspace.is_active = True
            hold.delete()
        workspace.save(update_fields=["is_active", "updated_at"])
        if data["action"] == "suspend_workspace":
            workspace.refresh_from_db(fields=["activation_revision"])
            hold.account_activation_revision = workspace.activation_revision
            hold.save(update_fields=["account_activation_revision"])
        return _record(workspace, data, request.user, reason, hold_version)


class OpsDestinationHoldView(StaffOpsView):
    def post(self, request, destination_id):
        _supervisor(request)
        if (
            not settings.HOOKSTRIDE_OPS_DJANGO_HOLDS_ENABLED
            and not settings.HOOKSTRIDE_OPS_GO_HOLD_REQUESTS_ENABLED
        ):
            raise RuntimeHoldUnavailable
        data = _input(DestinationHoldInput, request)
        reason = safe_text(data["reason"])
        with transaction.atomic():
            workspace = get_object_or_404(
                Account.objects.select_for_update(no_key=True), pk=data["workspaceId"],
            )
            project = get_object_or_404(
                Project.objects.select_for_update(no_key=True), pk=data["projectId"],
                account=workspace, is_active=True, environment=Project.Environment.PRODUCTION,
            )
            target = get_object_or_404(
                Endpoint.objects.select_for_update(of=("self",)),
                pk=destination_id, project=project,
            )
            if OpsGoWorkspaceHoldRequest.objects.filter(
                workspace=workspace, request_id=data["requestId"],
            ).exists():
                raise HoldConflict("This request ID is already recorded for a Go workspace hold.")
            if project.django_admission_epoch and settings.HOOKSTRIDE_OPS_GO_HOLD_REQUESTS_ENABLED:
                return queue_destination_hold(
                    workspace, project, target, data, request.user, reason,
                )
            _check_available()
            if OpsGoDestinationHoldRequest.objects.filter(
                workspace=workspace, request_id=data["requestId"],
            ).exists():
                raise HoldConflict("This request ID is already recorded for Go.")
            if previous := _previous(workspace, data, request.user, reason, target.pk):
                return _receipt(previous)
            _check_runtime(workspace)
            hold = DjangoDeliveryHold.objects.filter(endpoint=target).first()
            if data["action"] == "pause_destination":
                if not workspace.is_active or not target.is_active or hold:
                    raise HoldConflict("Only an active destination can be paused.")
                hold_version = DjangoDeliveryHold.objects.create(endpoint=target).pk
            else:
                if not hold or hold.pk != data["holdVersion"]:
                    raise HoldConflict("Refresh the destination before removing its Ops hold.")
                hold_version = hold.pk
                hold.delete()
            return _record(workspace, data, request.user, reason, hold_version, destination=target)
