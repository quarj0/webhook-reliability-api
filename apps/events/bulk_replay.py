"""Bounded, atomic replay of selected failed deliveries."""
from django.db import transaction
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response

from apps.billing.plan_policy import FEATURE_PLANS
from apps.billing.workspace_entitlements import effective_resource_plan, lock_workspace
from apps.controlplane.access import (
    get_project_membership,
    lock_project_control_actor,
    require_role,
    revalidate_project_control_actor,
)
from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.controlplane.models import AccountMembership, ControlToken, WorkspaceAuditEvent
from apps.events import go_dashboard_replay, go_history
from apps.events.delivery_plane import DjangoDeliveryDisabled, require_django_delivery
from apps.events.django_admission import production_fleet_requires_go_admission
from apps.webhooks.models import Endpoint, Event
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
    return effective_resource_plan(project.account_id) in FEATURE_PLANS["bulk_replay"]


class ProjectBulkReplayView(ControlPlaneAuthenticatedView):
    @extend_schema(responses={200: dict})
    def get(self, request, project_id):
        project, member = get_project_membership(request.user, project_id)
        require_role(member, AccountMembership.Role.DEVELOPER)
        included = eligible(project)
        if go_history.uses_go_history(project):
            if not request.path.startswith("/control/v2/"):
                raise go_history.GoHistoryReadOnly
            capabilities = go_dashboard_replay.capability(project)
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
            **({"receipt_protocol": "django-v1"} if writable and
                dashboard_receipts_supported(request, project) else {}),
            "manual_available": writable,
            "available": included and writable,
            "max_batch": MAX_BATCH,
        }, headers={"Cache-Control": "private, no-store"})

    @extend_schema(request=BulkReplayInput, responses={201: dict, 200: dict})
    @transaction.atomic
    def post(self, request, project_id):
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
            if not request.path.startswith("/control/v2/"):
                raise go_history.GoHistoryReadOnly
            project = go_dashboard_replay.locked_replay_project(request, project_id)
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


def dashboard_receipts_supported(request, project):
    token = request.auth
    return (
        request.path.startswith("/control/v2/")
        and project.environment == project.Environment.PRODUCTION
        and not production_fleet_requires_go_admission()
        and not project.django_admission_epoch
        and not go_history.uses_go_history(project)
        and getattr(token, "name", None) == "Dashboard session"
        and not getattr(token, "purpose", "")
        and token.login_method != ControlToken.LoginMethod.SAML
    )


class DashboardReplayInput(BulkReplayInput):
    mode = serializers.ChoiceField(choices=("single", "bulk"))


class DashboardReplayView(ControlPlaneAuthenticatedView):
    """Only the existing Django owner may deliver this request. Never retry Go here."""

    @extend_schema(request=DashboardReplayInput, responses={200: dict})
    @transaction.atomic
    def post(self, request, project_id):
        form = DashboardReplayInput(data=request.data)
        form.is_valid(raise_exception=True)
        ids = sorted(form.validated_data["event_ids"])
        mode = form.validated_data["mode"]
        if len(ids) > 25 or (mode == "single" and len(ids) != 1):
            raise ValidationError("Choose one event or up to 25 failed events.")
        project, member = get_project_membership(request.user, project_id)
        require_role(member, AccountMembership.Role.DEVELOPER)
        project = lock_project_control_actor(request, project)
        if not dashboard_receipts_supported(request, project):
            raise PermissionDenied("This project cannot use Django dashboard replay.")
        require_django_delivery(project.pk)
        # The workspace and project locks serialize concurrent retries, even
        # after the original payload or the newly queued event has expired.
        lookup = dict(
            account_id=project.account_id, actor=request.user,
            action="project.dashboard_replay", subject=str(form.validated_data["request_id"]),
        )
        selection = {"project": str(project.pk), "mode": mode, "ids": list(map(str, ids))}
        prior = WorkspaceAuditEvent.objects.filter(**lookup).first()
        if prior:
            if prior.metadata.get("selection") != selection:
                raise ValidationError("Replay request already bound to another selection.")
            results = [{**row, "status": 200} for row in prior.metadata["results"]]
        else:
            if mode == "bulk" and not eligible(project):
                raise PermissionDenied("Bulk replay requires Flex or Team.")
            states = [Event.Status.FAILED]
            if mode == "single":
                states.append(Event.Status.DELIVERED)
            events = list(Event.objects.select_for_update().select_related("endpoint").filter(
                pk__in=ids, endpoint__project=project, endpoint__is_active=True,
                endpoint__transport=Endpoint.Transport.HTTP, status__in=states,
            ).order_by("pk"))
            if len(events) != len(ids):
                raise ValidationError("The selected HTTP deliveries cannot be replayed.")
            revalidate_project_control_actor(
                request, project, minimum_role=AccountMembership.Role.DEVELOPER,
            )
            consume_event_quota(project, quantity=len(events))
            results = []
            for source in events:
                child = Event.objects.create(
                    endpoint=source.endpoint, replayed_from=source,
                    event_type=source.event_type, payload=source.payload,
                )
                results.append({"source_id": str(source.pk), "id": str(child.pk), "status": 201})
                transaction.on_commit(
                    lambda pk=str(child.pk): deliver_event.delay(pk), robust=True,
                )
            WorkspaceAuditEvent.objects.create(
                **lookup, metadata={"selection": selection, "results": results},
            )
        return Response(
            {"queued": len(results), "results": results},
            headers={"Cache-Control": "private, no-store"},
        )
