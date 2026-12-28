"""Authenticated project owner actions for repeat failure notifications."""

from datetime import timedelta

from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from apps.controlplane.access import get_project_membership, require_role
from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.controlplane.models import AccountMembership
from apps.webhooks.models import Endpoint

from .issues import issue_mute
from .models import FailureAlertIssueMute, FailureAlertOutbox, FailureAlertPreference


class ProjectAlertIssueView(ControlPlaneAuthenticatedView):
    @staticmethod
    def _issue(request, project_id, notification_id):
        project, membership = get_project_membership(request.user, project_id)
        require_role(membership, AccountMembership.Role.OWNER)
        return get_object_or_404(
            FailureAlertOutbox.objects.select_related("event").filter(
                Q(event__endpoint__project=project, issue_http_status__isnull=False) | Q(
                    go_event_id__isnull=False, go_issue_http_status__isnull=False,
                    go_destination_id__in=Endpoint.objects.filter(project=project).values("pk"),
                ),
            ),
            pk=notification_id,
            project=project,
        )

    @staticmethod
    def _key(notice):
        return {
            "project_id": notice.project_id,
            "destination_id": notice.issue_destination_id,
            "http_status": notice.http_issue_status,
        }

    @staticmethod
    def _response(notice, mute):
        until = mute.snoozed_until if mute and mute.snoozed_until else None
        if mute and mute.ignored:
            state = "ignored"
        elif until and until > timezone.now():
            state = "snoozed"
        else:
            state = "active"
            until = None
        response = Response({
            "notification_id": str(notice.pk),
            "destination_id": str(notice.issue_destination_id),
            "event_id": str(notice.event_id or notice.go_event_id),
            "http_status": notice.http_issue_status,
            "state": state,
            "snoozed_until": until.isoformat() if until else None,
        })
        response["Cache-Control"] = "private, no-store"
        return response

    @extend_schema(responses={200: dict})
    def get(self, request, project_id, notification_id):
        notice = self._issue(request, project_id, notification_id)
        return self._response(notice, issue_mute(**self._key(notice)))

    @extend_schema(request={"application/json": dict}, responses={200: dict})
    def patch(self, request, project_id, notification_id):
        notice = self._issue(request, project_id, notification_id)
        if not isinstance(request.data, dict) or set(request.data) != {"action"}:
            raise ValidationError({"action": "Choose Ignore, Snooze, or Unmute."})
        action = request.data["action"]
        if action not in ("ignore", "snooze_1h", "snooze_24h", "unmute"):
            raise ValidationError({"action": "Choose Ignore, Snooze, or Unmute."})

        key = self._key(notice)
        with transaction.atomic():
            # Match the admission lock order: preference, issue mute, then outbox.
            get_object_or_404(
                FailureAlertPreference.objects.select_for_update(),
                project_id=notice.project_id,
            )
            if action == "unmute":
                FailureAlertIssueMute.objects.filter(**key).delete()
                return self._response(notice, None)
            until = (
                None if action == "ignore" else
                timezone.now() + timedelta(hours=1 if action == "snooze_1h" else 24)
            )
            mute, _ = FailureAlertIssueMute.objects.update_or_create(
                **key, defaults={"ignored": action == "ignore", "snoozed_until": until}
            )

            # Do not replay already reserved alerts when the issue is unmuted.
            FailureAlertOutbox.objects.filter(
                Q(event__endpoint_id=notice.issue_destination_id,
                  issue_http_status=notice.http_issue_status) | Q(
                    go_destination_id=notice.issue_destination_id, go_event_id__isnull=False,
                    go_issue_http_status=notice.http_issue_status,
                ),
                project_id=notice.project_id,
                status__in=(FailureAlertOutbox.Status.PENDING, FailureAlertOutbox.Status.SENDING),
            ).update(
                status=FailureAlertOutbox.Status.SUPPRESSED,
                next_attempt_at=None, lease_id=None, lease_until=None,
            )
            return self._response(notice, mute)


class ProjectAlertIssueMutesView(ControlPlaneAuthenticatedView):
    """Manage mutes even after the original delivery is no longer retained."""

    @staticmethod
    def _query(request, project_id):
        project, membership = get_project_membership(request.user, project_id)
        require_role(membership, AccountMembership.Role.OWNER)
        return FailureAlertIssueMute.objects.filter(project=project, destination__project=project)

    @extend_schema(responses={200: dict})
    def get(self, request, project_id):
        query = self._query(request, project_id)
        before = request.query_params.get("before")
        if before is not None:
            if len(before) > 19 or not before.isascii() or not before.isdigit():
                raise ValidationError({"before": "Invalid page cursor."})
            cursor = int(before)
            if not 0 < cursor <= 2**63 - 1:
                raise ValidationError({"before": "Invalid page cursor."})
            query = query.filter(pk__lt=cursor)
        rows = list(query.filter(
            Q(ignored=True) | Q(snoozed_until__gt=timezone.now()),
        ).select_related("destination").order_by("-pk")[:51])
        response = Response({
            "results": [{
                "id": mute.pk,
                "destination_id": str(mute.destination_id),
                "destination_name": mute.destination.name,
                "http_status": mute.http_status,
                "state": "ignored" if mute.ignored else "snoozed",
                "snoozed_until": mute.snoozed_until.isoformat() if mute.snoozed_until else None,
            } for mute in rows[:50]],
            "next_before": rows[49].pk if len(rows) == 51 else None,
        })
        response["Cache-Control"] = "private, no-store"
        return response


class ProjectAlertIssueMuteDetailView(ControlPlaneAuthenticatedView):
    @extend_schema(responses={204: None})
    def delete(self, request, project_id, mute_id):
        query = ProjectAlertIssueMutesView._query(request, project_id)
        with transaction.atomic():
            get_object_or_404(
                FailureAlertPreference.objects.select_for_update(), project_id=project_id,
            )
            mute = get_object_or_404(query, pk=mute_id)
            mute.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)
