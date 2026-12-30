"""Owner-managed, verified-recipient, per-project failure alert controls."""

from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from apps.controlplane.access import (
    get_project_membership,
    lock_project_control_actor,
    reauthenticate_control_actor,
    require_role,
)
from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.controlplane.models import AccountMembership

from .credits import credit_snapshot, paid_admission_available
from .entitlements import (
    FREE_HOURLY_LIMIT,
    active_alert_rule,
    active_failure_alert,
    paid_alert_plan,
    require_active_alert_rule,
)
from .fanout_settings import CHANNELS, eligible_channels
from .models import FailureAlertOutbox, FailureAlertPreference, ProjectAlertPolicy
from .policy import (
    MAX_PER_PROJECT_HOUR,
    included_limit,
    locked_policy,
    locked_window,
    workspace_budget_snapshot,
)
from .recovery_tasks import available, plan_allows_recovery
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
        paid = paid_alert_plan(project.account_id)
        recovery = paid and plan_allows_recovery(project)
        recovery_available = recovery and available(project)
        failure_enabled = active_failure_alert(preference, user)
        limit = MAX_PER_PROJECT_HOUR if paid else FREE_HOURLY_LIMIT
        channels = eligible_channels(project) if paid else {"email"}
        return {
            "enabled": failure_enabled,
            "alert_entitlements": {
                "tier": "paid" if paid else "free",
                "max_alerts_per_hour": limit,
                "recovery": recovery,
                "recovery_available": recovery_available,
                "channels": [kind for kind in CHANNELS if kind in channels],
                "settings_enabled": failure_enabled or active_alert_rule(
                    project, user, recovery_available=recovery_available,
                ),
            },
            "recipient_email": user.email,
            "recipient_policy": "verified_workspace_owner_only",
            "max_alerts_per_hour": limit,
            "alerts_per_hour": included_limit(project.pk, paid=paid),
            "workspace_notification_budget": workspace_budget_snapshot(project.account_id),
            "notification_credits": credit_snapshot(project.account_id),
            "paid_alerts_enabled": paid and ProjectAlertPolicy.objects.filter(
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
            if type(enabled) is not bool or (
                enabled
                and (not paid_admission_available() or not paid_alert_plan(project.account_id))
            ):
                raise ValidationError({
                    "detail": "Paid notifications are not available or the setting is invalid.",
                })
            with transaction.atomic():
                if enabled:
                    require_active_alert_rule(project, request.user)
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
        if not paid_alert_plan(project.account_id):
            raise ValidationError({
                "alerts_per_hour": "Free includes one notification per UTC hour.",
            })
        with transaction.atomic():
            require_active_alert_rule(project, request.user)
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
        if not settings.RESEND_API_KEY or not (
            settings.SUPPORT_EMAIL_FROM or settings.AUTH_EMAIL_FROM
        ):
            return Response({"detail": "Email delivery is not configured."}, status=503)
        with transaction.atomic():
            project = lock_project_control_actor(
                request, project, minimum_role=AccountMembership.Role.OWNER,
            )
            # Recheck opt-in under the same preference lock as failure admission.
            current = FailureAlertPreference.objects.select_for_update().select_related(
                "owner", "project__account",
            ).filter(project=project, enabled=True, owner=request.user).first()
            from .fanout_settings import email_tests_allowed
            if not email_tests_allowed(project.pk, request.user.pk):
                raise ValidationError({"detail": "Enable failure notifications for email first."})
            if current is None or not owner_is_verified(current):
                raise ValidationError({"detail": "Enable alerts for your verified email first."})
            counter, limit = locked_window(project.pk)
            paid = paid_alert_plan(project.account_id)
            test_limit = 5 if paid else 1
            used = max(counter.test_email_count, int(counter.test_reserved))
            if used >= test_limit:
                return Response(
                    {"detail": (
                        f"Test email limit reached ({test_limit} per hour). "
                        "Try again next UTC hour."
                    )},
                    status=status.HTTP_429_TOO_MANY_REQUESTS,
                )
            if not paid and counter.reserved_count >= limit:
                return Response(
                    {"detail": (
                        "Your project or workspace notification allowance has been reached."
                    )},
                    status=status.HTTP_429_TOO_MANY_REQUESTS,
                )
            reauthenticate_control_actor(request)
            ordinal = used + 1
            counter.test_reserved = True
            counter.test_email_count = ordinal
            fields = ["test_reserved", "test_email_count"]
            if not paid:
                counter.reserved_count += 1
                fields.append("reserved_count")
            counter.save(update_fields=fields)
            args = (str(project.id), str(request.user.id), counter.pk)
            if ordinal != 1:
                args += (ordinal,)
            transaction.on_commit(
                lambda: send_test_failure_alert.delay(*args), robust=True,
            )
        return Response({"queued": True}, status=status.HTTP_202_ACCEPTED)
