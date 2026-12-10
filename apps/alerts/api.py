"""Owner-managed, verified-recipient, per-project failure alert controls."""

from datetime import UTC, timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import Count
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from apps.controlplane.access import get_project_membership, require_role
from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.controlplane.models import AccountMembership

from .models import FailureAlertOutbox, FailureAlertPreference
from .tasks import MAX_PER_PROJECT_HOUR, owner_is_verified, send_test_failure_alert


class ProjectFailureAlertsView(ControlPlaneAuthenticatedView):
    def _owner(self, request, project_id):
        project, membership = get_project_membership(request.user, project_id)
        require_role(membership, AccountMembership.Role.OWNER)
        return project

    @extend_schema(responses={200: dict})
    def get(self, request, project_id):
        project = self._owner(request, project_id)
        preference = FailureAlertPreference.objects.filter(project=project).first()
        response = Response({
            **self._snapshot(project, preference, request.user),
            "notification_activity": self._activity(project),
        })
        response["Cache-Control"] = "private, no-store"
        return response

    @staticmethod
    def _activity(project):
        end = timezone.now().astimezone(UTC)
        start = end - timedelta(hours=24)
        rows = FailureAlertOutbox.objects.filter(
            project=project, created_at__gte=start, created_at__lt=end,
        )
        counts = dict(
            rows.order_by().values("status").annotate(count=Count("pk"))
            .values_list("status", "count")
        )
        recent = list(rows.order_by("-created_at", "-pk").values(
            "created_at", "status",
        )[:10])
        return {
            "window_start": start,
            "window_end": end,
            "counts": {
                status_key: counts.get(status_key, 0)
                for status_key in FailureAlertOutbox.Status.values
            },
            "recent": recent,
        }

    @staticmethod
    def _snapshot(project, preference, user):
        past_day = timezone.now() - timedelta(hours=24)
        summary = FailureAlertOutbox.objects.filter(
            project=project, created_at__gte=past_day
        )
        return {
            "enabled": bool(preference and preference.enabled),
            "recipient_email": user.email,
            "recipient_policy": "verified_workspace_owner_only",
            "max_alerts_per_hour": MAX_PER_PROJECT_HOUR,
            "suppressed_last_24h": summary.filter(
                status=FailureAlertOutbox.Status.SUPPRESSED
            ).count(),
            "pending_last_24h": summary.filter(
                status__in=[
                    FailureAlertOutbox.Status.PENDING,
                    FailureAlertOutbox.Status.SENDING,
                ]
            ).count(),
        }

    @extend_schema(request={"application/json": dict}, responses={200: dict})
    def put(self, request, project_id):
        project = self._owner(request, project_id)
        if not isinstance(request.data, dict) or set(request.data) != {"enabled"}:
            raise ValidationError({"enabled": "Provide only an enabled boolean."})
        enabled = request.data["enabled"]
        if type(enabled) is not bool:
            raise ValidationError({"enabled": "Use true or false."})
        with transaction.atomic():
            preference, _ = FailureAlertPreference.objects.select_for_update().get_or_create(
                project=project, defaults={
                    "owner": request.user, "enabled": False,
                }
            )
            preference.owner = request.user
            if enabled and not owner_is_verified(preference):
                raise ValidationError({
                    "enabled": "A verified workspace owner email is required."
                })
            if not enabled:
                FailureAlertOutbox.objects.filter(
                    project=project,
                    status__in=[
                        FailureAlertOutbox.Status.PENDING,
                        FailureAlertOutbox.Status.SENDING,
                    ],
                ).update(
                    status=FailureAlertOutbox.Status.SUPPRESSED,
                    lease_id=None, lease_until=None, next_attempt_at=None,
                )
            preference.enabled = enabled
            preference.save(update_fields=["enabled", "owner", "updated_at"])
        response = Response(self._snapshot(project, preference, request.user))
        response["Cache-Control"] = "private, no-store"
        return response


class ProjectFailureAlertTestView(ControlPlaneAuthenticatedView):
    @extend_schema(request=None, responses={202: dict})
    def post(self, request, project_id):
        project, membership = get_project_membership(request.user, project_id)
        require_role(membership, AccountMembership.Role.OWNER)
        preference = FailureAlertPreference.objects.select_related(
            "owner", "project__account"
        ).filter(project=project, enabled=True, owner=request.user).first()
        if preference is None or not owner_is_verified(preference):
            raise ValidationError({"detail": "Enable alerts for your verified email first."})
        if not settings.RESEND_API_KEY or not (
            settings.SUPPORT_EMAIL_FROM or settings.AUTH_EMAIL_FROM
        ):
            return Response({"detail": "Email delivery is not configured."}, status=503)
        from django.core.cache import cache
        if not cache.add(
            f"alert:test:{project.id}", "1", timeout=3600
        ):
            return Response({"detail": "A test notification was requested recently."}, status=429)
        transaction.on_commit(
            lambda: send_test_failure_alert.delay(str(project.id), str(request.user.id)),
            robust=True,
        )
        return Response({"queued": True}, status=status.HTTP_202_ACCEPTED)
