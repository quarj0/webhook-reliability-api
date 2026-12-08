"""Owner-managed, verified-recipient, per-project failure alert controls."""

from datetime import UTC, timedelta

from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from apps.controlplane.access import get_project_membership, require_role
from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.controlplane.models import AccountMembership, ProjectSubscription

from .models import FailureAlertOutbox, FailureAlertPreference, FailureAlertRateWindow
from .tasks import (
    MAX_PAID_TEST_EMAILS_PER_HOUR,
    MAX_PER_PROJECT_HOUR,
    owner_is_verified,
    send_test_failure_alert,
)


def _paid_test_workspace(account_id, now):
    """Use the same eligible Flex/Team billing records as typed routing."""
    return ProjectSubscription.objects.filter(
        project__account_id=account_id,
        provider__in=(ProjectSubscription.Provider.DIRECT, ProjectSubscription.Provider.MANUAL),
        status=ProjectSubscription.Status.ACTIVE,
        plan_code__in=("team", "flex"),
    ).filter(
        Q(plan_code="flex") | Q(current_period_end__isnull=True) | Q(current_period_end__gt=now),
    ).exists()


class ProjectFailureAlertsView(ControlPlaneAuthenticatedView):
    def _owner(self, request, project_id):
        project, membership = get_project_membership(request.user, project_id)
        require_role(membership, AccountMembership.Role.OWNER)
        return project

    @extend_schema(responses={200: dict})
    def get(self, request, project_id):
        project = self._owner(request, project_id)
        preference = FailureAlertPreference.objects.filter(project=project).first()
        response = Response(self._snapshot(project, preference, request.user))
        response["Cache-Control"] = "private, no-store"
        return response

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
        with transaction.atomic():
            preference = (
                FailureAlertPreference.objects.select_for_update(of=("self",))
                .select_related("owner", "project__account")
                .filter(project=project, enabled=True, owner=request.user)
                .first()
            )
            if preference is None or not owner_is_verified(preference):
                raise ValidationError({"detail": "Enable alerts for your verified email first."})
            if not settings.RESEND_API_KEY or not (
                settings.SUPPORT_EMAIL_FROM or settings.AUTH_EMAIL_FROM
            ):
                return Response({"detail": "Email delivery is not configured."}, status=503)

            now = timezone.now().astimezone(UTC)
            args = (str(project.pk), str(request.user.pk))
            if _paid_test_workspace(project.account_id, now):
                counter, _ = FailureAlertRateWindow.objects.select_for_update().get_or_create(
                    project=project, window_start=now.replace(minute=0, second=0, microsecond=0),
                )
                if counter.test_email_count >= MAX_PAID_TEST_EMAILS_PER_HOUR:
                    return Response(
                        {"detail": (
                            f"Test email limit reached ({MAX_PAID_TEST_EMAILS_PER_HOUR} per hour). "
                            "Try again next UTC hour."
                        )},
                        status=status.HTTP_429_TOO_MANY_REQUESTS,
                    )
                counter.test_email_count += 1
                counter.save(update_fields=["test_email_count"])
                args += (counter.pk, counter.test_email_count)
            elif not cache.add(f"alert:test:{project.pk}", "1", timeout=3600):
                return Response(
                    {"detail": "Test email limit reached (1 per hour)."},
                    status=status.HTTP_429_TOO_MANY_REQUESTS,
                )

            transaction.on_commit(lambda: send_test_failure_alert.delay(*args), robust=True)
        return Response({"queued": True}, status=status.HTTP_202_ACCEPTED)
