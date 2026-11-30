"""Owner-managed, verified-recipient, per-project failure alert controls."""

from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from apps.controlplane.access import get_project_membership, require_role
from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.controlplane.models import AccountMembership

from .channels import active_channel, channel_defaults
from .credits import credit_snapshot, paid_admission_available
from .models import (
    ExternalNotificationTest,
    FailureAlertOutbox,
    FailureAlertPreference,
    ProjectAlertPolicy,
)
from .policy import (
    MAX_PER_PROJECT_HOUR,
    included_limit,
    locked_policy,
    locked_window,
    workspace_budget_snapshot,
)
from .tasks import owner_is_verified, send_test_failure_alert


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
            "alerts_per_hour": included_limit(project.pk),
            "workspace_notification_budget": workspace_budget_snapshot(project.account_id),
            "notification_credits": credit_snapshot(project.account_id),
            "paid_alerts_enabled": ProjectAlertPolicy.objects.filter(
                project=project, paid_alerts_enabled=True,
            ).exists(),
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


    @extend_schema(request={"application/json": dict}, responses={200: dict})
    def patch(self, request, project_id):
        project = self._owner(request, project_id)
        if isinstance(request.data, dict) and set(request.data) == {"paid_alerts_enabled"}:
            enabled = request.data["paid_alerts_enabled"]
            if type(enabled) is not bool or (enabled and not paid_admission_available()):
                raise ValidationError({
                    "detail": "Paid notifications are not available or the setting is invalid.",
                })
            with transaction.atomic():
                policy = locked_policy(project.pk)
                policy.paid_alerts_enabled = enabled
                policy.save(update_fields=["paid_alerts_enabled"])
            preference = FailureAlertPreference.objects.filter(project=project).first()
            return Response(self._snapshot(project, preference, request.user),
                            headers={"Cache-Control": "private, no-store"})
        if not isinstance(request.data, dict) or set(request.data) != {"alerts_per_hour"}:
            raise ValidationError({"alerts_per_hour": "Provide only the hourly alert limit."})
        limit = request.data["alerts_per_hour"]
        if type(limit) is not int or not 1 <= limit <= MAX_PER_PROJECT_HOUR:
            raise ValidationError({"alerts_per_hour": "Choose an integer from 1 to 5."})
        with transaction.atomic():
            policy = locked_policy(project.pk)
            policy.included_per_hour = limit
            policy.save(update_fields=["included_per_hour"])
        preference = FailureAlertPreference.objects.filter(project=project).first()
        return Response(
            self._snapshot(project, preference, request.user),
            headers={"Cache-Control": "private, no-store"},
        )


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
        with transaction.atomic():
            # Recheck opt-in under the same preference lock as failure admission.
            current = FailureAlertPreference.objects.select_for_update().select_related(
                "owner", "project__account",
            ).filter(project=project, enabled=True, owner=request.user).first()
            if current is None or not owner_is_verified(current):
                raise ValidationError({"detail": "Enable alerts for your verified email first."})
            selection = channel_defaults(project.pk, current.owner_id)
            kind = selection.get("channel_kind", "email")
            candidate = ExternalNotificationTest(
                project=project, owner=request.user, **selection,
            )
            if kind == "email":
                if not settings.RESEND_API_KEY or not (
                    settings.SUPPORT_EMAIL_FROM or settings.AUTH_EMAIL_FROM
                ):
                    return Response({"detail": "Email delivery is not configured."}, status=503)
            elif not active_channel(candidate):
                raise ValidationError({"detail": "Selected notification channel is unavailable."})
            counter, limit = locked_window(project.pk)
            if counter.test_reserved or counter.reserved_count >= limit:
                return Response({"detail": "Hourly notification allowance reached."}, status=429)
            counter.test_reserved = True
            counter.reserved_count += 1
            counter.save(update_fields=["test_reserved", "reserved_count"])
            if kind == "email":
                transaction.on_commit(
                    lambda: send_test_failure_alert.delay(
                        str(project.id), str(request.user.id), counter.pk,
                    ),
                    robust=True,
                )
            else:
                candidate.window = counter
                candidate.save(force_insert=True)
        return Response({"queued": True, "channel": kind}, status=status.HTTP_202_ACCEPTED)
