"""Separate explicit opt-in for recovery alerts; terminal alert semantics stay unchanged."""

from django.db import transaction
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.response import Response

from apps.controlplane.access import get_project_membership, require_role
from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.controlplane.models import AccountMembership

from .models import FailureAlertOutbox, RecoveryAlertOutbox, RecoveryAlertPreference
from .recovery_tasks import available
from .tasks import owner_is_verified

Status = FailureAlertOutbox.Status


class ProjectRecoveryAlertsView(ControlPlaneAuthenticatedView):
    def _project(self, request, project_id):
        project, membership = get_project_membership(request.user, project_id)
        require_role(membership, AccountMembership.Role.OWNER)
        return project

    @staticmethod
    def _snapshot(project, pref, user):
        return Response({
            "enabled": bool(pref and pref.enabled and pref.owner_id == user.pk),
            "recipient_email": user.email,
            "history_gap": bool(pref and pref.history_gap),
        }, headers={"Cache-Control": "private, no-store"})

    @extend_schema(responses={200: dict})
    def get(self, request, project_id):
        project = self._project(request, project_id)
        if not available(project):
            raise NotFound()
        pref = RecoveryAlertPreference.objects.filter(project=project).first()
        return self._snapshot(project, pref, request.user)

    @extend_schema(request={"application/json": dict}, responses={200: dict})
    def put(self, request, project_id):
        project = self._project(request, project_id)
        if (
            not isinstance(request.data, dict) or set(request.data) != {"enabled"}
            or type(request.data["enabled"]) is not bool
        ):
            raise ValidationError({"enabled": "Provide only an enabled boolean."})
        enabled = request.data["enabled"]
        if enabled and not available(project):
            raise NotFound()
        with transaction.atomic():
            if enabled:
                pref, _ = RecoveryAlertPreference.objects.select_for_update().get_or_create(
                    project=project, defaults={"owner": request.user},
                )
            else:
                pref = RecoveryAlertPreference.objects.select_for_update().filter(
                    project=project,
                ).first()
                if pref is None:
                    return self._snapshot(project, None, request.user)
            changed = pref.owner_id != request.user.pk or pref.enabled != enabled
            pref.owner = request.user
            if enabled and not owner_is_verified(pref):
                raise ValidationError({"enabled": "A verified workspace owner email is required."})
            if changed:
                RecoveryAlertOutbox.objects.filter(
                    project=project, status__in=[Status.PENDING, Status.SENDING],
                ).update(
                    status=Status.SUPPRESSED, lease_id=None, lease_until=None, next_attempt_at=None,
                )
                pref.enabled_at = timezone.now() if enabled else None
                pref.enabled = enabled
                pref.save(update_fields=["owner", "enabled", "enabled_at"])
        return self._snapshot(project, pref, request.user)
