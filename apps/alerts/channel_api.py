"""Notification channel preferences; credentials are write-only."""
import uuid

from django.core.exceptions import ImproperlyConfigured
from django.db import transaction
from drf_spectacular.utils import extend_schema
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from apps.controlplane.access import get_project_membership, require_role
from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.controlplane.models import AccountMembership
from apps.webhooks.models import Project

from .channels import KINDS, available_channels, seal_channel, validate_target
from .entitlements import require_active_alert_rule
from .models import ProjectAlertChannelMode, ProjectNotificationChannel


def snapshot(project, owner):
    config = ProjectNotificationChannel.objects.filter(project=project).first()
    available = available_channels(project)
    return {
        "available": ["email", *available],
        "selected": config.kind if config else "email",
        "configured": bool(config),
        "active": not config or (config.kind in available and config.owner_id == owner.pk),
    }


class ProjectNotificationChannelView(ControlPlaneAuthenticatedView):
    def _project(self, request, project_id):
        project, membership = get_project_membership(request.user, project_id)
        require_role(membership, AccountMembership.Role.OWNER)
        return project

    @extend_schema(responses={200: dict})
    def get(self, request, project_id):
        project = self._project(request, project_id)
        return Response(
            snapshot(project, request.user), headers={"Cache-Control": "private, no-store"},
        )

    @extend_schema(request={"application/json": dict}, responses={200: dict})
    def put(self, request, project_id):
        project = self._project(request, project_id)
        data = request.data
        if not isinstance(data, dict):
            raise ValidationError({"detail": "Provide a notification channel."})
        require_active_alert_rule(project, request.user)
        kind = data.get("kind")
        if kind == "email":
            if set(data) != {"kind"}:
                raise ValidationError({"detail": "Email does not require credentials."})
            with transaction.atomic():
                Project.objects.select_for_update(no_key=True).get(pk=project.pk)
                if ProjectAlertChannelMode.objects.filter(project=project).exists():
                    raise ValidationError({"detail": "Use the independent channel settings."})
                ProjectNotificationChannel.objects.filter(project=project).delete()
        elif kind in KINDS:
            expected = {"kind", "url"} if kind == "slack" else {"kind", "url", "secret"}
            if set(data) != expected or kind not in available_channels(project):
                raise ValidationError({
                    "detail": "This notification channel is unavailable or incomplete.",
                })
            secret = data.get("secret", "")
            if kind == "webhook" and (not isinstance(secret, str) or not 32 <= len(secret) <= 256
                    or any(ord(c) < 33 or ord(c) > 126 for c in secret)):
                raise ValidationError({
                    "detail": "Use a 32–256 character ASCII signing secret without spaces.",
                })
            try:
                url = validate_target(kind, data["url"], resolve_dns=True)
                revision = uuid.uuid4()
                encrypted = seal_channel(project.pk, revision, url, secret)
            except (ValueError, ImproperlyConfigured):
                raise ValidationError({
                    "detail": "Notification destination or encryption configuration is invalid.",
                }) from None
            with transaction.atomic():
                Project.objects.select_for_update(no_key=True).get(pk=project.pk)
                if ProjectAlertChannelMode.objects.filter(project=project).exists():
                    raise ValidationError({"detail": "Use the independent channel settings."})
                if kind not in available_channels(project):
                    raise ValidationError({
                        "detail": "Notification channel is no longer available.",
                    })
                ProjectNotificationChannel.objects.update_or_create(project=project, defaults={
                    "owner": request.user, "kind": kind,
                    "revision": revision, "ciphertext": encrypted,
                })
        else:
            raise ValidationError({"detail": "Choose email, Slack or custom webhook."})
        return Response(
            snapshot(project, request.user), headers={"Cache-Control": "private, no-store"},
        )
