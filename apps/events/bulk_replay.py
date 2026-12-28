"""Bounded, atomic replay of selected failed deliveries."""
from django.db import transaction
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response

from apps.billing.plan_policy import FEATURE_PLANS
from apps.billing.workspace_entitlements import feature_tier, lock_workspace
from apps.controlplane.access import get_project_membership, require_role
from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.controlplane.models import AccountMembership, WorkspaceAuditEvent
from apps.events import go_dashboard_replay, go_history, versioned_control_bridge
from apps.events.delivery_plane import DjangoDeliveryDisabled, require_django_delivery
from apps.webhooks.models import Event
from apps.webhooks.tasks import deliver_event
from apps.webhooks.usage import consume_event_quota

MAX_BATCH = 100
ACTION = "project.bulk_replay"


class BulkReplayInput(serializers.Serializer):
    request_id = serializers.UUIDField()
    event_ids = serializers.ListField(
        child=serializers.UUIDField(), min_length=1, max_length=MAX_BATCH,
    )

    def validate_event_ids(self, value):
        if len(set(value)) != len(value):
            raise serializers.ValidationError("Select each event only once.")
        return value


def eligible(project):
    return feature_tier(project.account_id) in FEATURE_PLANS["bulk_replay"]


class ProjectBulkReplayView(ControlPlaneAuthenticatedView):
    @extend_schema(responses={200: dict})
    def get(self, request, project_id):
        project, member = get_project_membership(request.user, project_id)
        require_role(member, AccountMembership.Role.DEVELOPER)
        included = eligible(project)
        if go_history.uses_go_history(project):
            capabilities = (
                versioned_control_bridge.capability(request,project_id)
                if versioned_control_bridge.has_source_history(project.account_id)
                else go_dashboard_replay.capability(project)
            )
            return Response({
                **capabilities, "included": included, "runtime": "go",
                "available": included and capabilities["available"],
            }, headers={"Cache-Control": "private, no-store"})
        try:
            require_django_delivery(project.pk)
            writable = True
        except DjangoDeliveryDisabled:
            writable = False
        return Response({
            "included": included,
            "runtime": "django",
            "manual_available": writable,
            "available": included and writable,
            "max_batch": MAX_BATCH,
        }, headers={"Cache-Control": "private, no-store"})

    @extend_schema(request=BulkReplayInput, responses={201: dict, 200: dict})
    def post(self, request, project_id):
        project,member=get_project_membership(request.user,project_id)
        require_role(member,AccountMembership.Role.DEVELOPER)
        if go_history.uses_go_history(project) and versioned_control_bridge.has_source_history(
            project.account_id,
        ):
            form=BulkReplayInput(data=request.data)
            form.is_valid(raise_exception=True)
            ids=sorted(form.validated_data["event_ids"])
            if not eligible(project):
                raise PermissionDenied("Bulk replay requires a paid eligible plan.")
            result=versioned_control_bridge.bulk_replay(
                request,project_id,ids,form.validated_data["request_id"],
            )
            return Response(result,headers={"Cache-Control":"private, no-store"})
        return self._legacy_post(request,project_id)

    @transaction.atomic
    def _legacy_post(self, request, project_id):
        project, member = get_project_membership(request.user, project_id)
        require_role(member, AccountMembership.Role.DEVELOPER)
        form = BulkReplayInput(data=request.data)
        form.is_valid(raise_exception=True)
        ids = sorted(form.validated_data["event_ids"])
        request_id = str(form.validated_data["request_id"])
        lock_workspace(project.account_id)
        project, member = get_project_membership(request.user, project_id)
        require_role(member, AccountMembership.Role.DEVELOPER)
        if go_history.uses_go_history(project):
            project = go_dashboard_replay.locked_replay_project(request, project_id)
            if versioned_control_bridge.has_source_history(project.account_id):
                raise go_dashboard_replay.GoReplayUnavailable
            if not eligible(project):
                raise PermissionDenied("Bulk replay requires Flex or Team.")
            if len(ids) > go_dashboard_replay.MAX_GO_BATCH:
                raise ValidationError("Choose at most 25 failed events.")
            go_dashboard_replay.reserve_selection(
                project, request.user, request_id, ids, bulk=True,
            )
            try:
                result = go_dashboard_replay.bulk_replay(project, ids, request_id)
            except go_dashboard_replay.GoReplayUnavailable as exc:
                return Response({"detail": str(exc.detail)}, status=503,
                                headers={"Cache-Control": "private, no-store"})
            return Response(result, headers={"Cache-Control": "private, no-store"})
        prior = WorkspaceAuditEvent.objects.filter(
            account_id=project.account_id, actor=request.user,
            action=ACTION, subject=request_id,
        ).first()
        source_ids = [str(value) for value in ids]
        if prior:
            if (
                prior.metadata.get("project_id") != str(project.pk)
                or prior.metadata.get("source_ids") != source_ids
            ):
                raise ValidationError("This replay request ID was used for another selection.")
            return Response(
                {"queued": prior.metadata["queued"], "replays": prior.metadata["replays"]},
                headers={"Cache-Control": "private, no-store"},
            )
        if not eligible(project):
            raise PermissionDenied({
                "detail": "Bulk replay requires Flex or Team.",
                "code": "PLAN_FEATURE_REQUIRED",
            })
        require_django_delivery(project.pk)
        sources = list(Event.objects.select_for_update().select_related("endpoint").filter(
            pk__in=ids, endpoint__project=project,
        ).order_by("pk"))
        if len(sources) != len(ids):
            raise ValidationError("One or more selected events are unavailable.")
        if any(source.status != Event.Status.FAILED for source in sources):
            return Response(
                {"detail": "Only failed events can be replayed in bulk."},
                status=status.HTTP_409_CONFLICT,
            )
        consume_event_quota(project, quantity=len(sources))
        replays = []
        for source in sources:
            replay = Event.objects.create(
                endpoint=source.endpoint, replayed_from=source,
                event_type=source.event_type, payload=source.payload,
            )
            replays.append({"source_id": str(source.pk), "id": str(replay.pk)})
            transaction.on_commit(
                lambda event_id=str(replay.pk): deliver_event.delay(event_id), robust=True,
            )
        WorkspaceAuditEvent.objects.create(
            account_id=project.account_id, actor=request.user, action=ACTION,
            subject=request_id, metadata={
                "project_id": str(project.pk), "source_ids": source_ids,
                "queued": len(replays), "replays": replays,
            },
        )
        return Response(
            {"queued": len(replays), "replays": replays},
            status=status.HTTP_201_CREATED, headers={"Cache-Control": "private, no-store"},
        )
