"""Owner-only independent notification channel settings."""
import uuid

from django.core.exceptions import ImproperlyConfigured
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from apps.controlplane.access import (
    get_project_membership,
    lock_project_control_actor,
    require_role,
)
from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.controlplane.models import AccountMembership
from apps.ingress.secrets import decrypt_secret, encrypt_secret
from apps.webhooks.security import validate_public_webhook_url

from .channels import aad, available_channels, seal_channel, validate_target
from .entitlements import require_active_alert_rule
from .models import (
    AlertChannelDelivery,
    FailureAlertOutbox,
    FailureAlertPreference,
    ProjectAlertChannel,
    ProjectAlertChannelMode,
    ProjectNotificationChannel,
    RecoveryAlertOutbox,
    RecoveryAlertPreference,
)
from .providers import PROVIDERS, provider_target

CHANNELS = ("email", "webhook", "slack", *PROVIDERS)
PLAN_CHANNEL = {"discord": "slack", "teams": "slack", "pagerduty": "webhook"}


def eligible_channels(project):
    legacy = available_channels(project)
    providers = {kind for kind, plan_channel in PLAN_CHANNEL.items() if plan_channel in legacy}
    return {"email", *legacy, *providers}


def multi_mode(project_id):
    return ProjectAlertChannelMode.objects.filter(project_id=project_id).exists()


def _upgrade(project, owner):
    """Copy the previous selection unchanged; serialize with legacy writers."""
    _, created = ProjectAlertChannelMode.objects.get_or_create(project=project)
    if not created:
        return
    prior = ProjectNotificationChannel.objects.filter(project=project).first()
    if prior:
        ProjectAlertChannel.objects.create(
            project=project, owner_id=prior.owner_id, kind=prior.kind, enabled=True,
            revision=prior.revision, ciphertext=prior.ciphertext,
        )
    else:
        # Failure and recovery opt-ins may belong to different verified owners.
        # Preserve the previous email default for each, even if someone else edits a channel.
        owner_ids = {owner.pk}
        for pref in (FailureAlertPreference, RecoveryAlertPreference):
            saved = pref.objects.filter(project=project).values_list("owner_id", flat=True)
            owner_ids.update(saved)
        ProjectAlertChannel.objects.bulk_create([
            ProjectAlertChannel(project=project, owner_id=owner_id, kind="email", enabled=True)
            for owner_id in owner_ids
        ])


RULES = {"failure": FailureAlertPreference, "recovery": RecoveryAlertPreference}


def _snapshot(project, owner):
    eligible = eligible_channels(project)
    defaults = {name: model.objects.filter(project=project, owner=owner, enabled=True).exists()
                for name, model in RULES.items()}
    if multi_mode(project.pk):
        rows = {row.kind: row for row in ProjectAlertChannel.objects.filter(
            project=project, owner=owner,
        )}
    else:
        legacy = ProjectNotificationChannel.objects.filter(project=project).first()
        rows = {}
        if not legacy or legacy.owner_id == owner.pk:
            kind = legacy.kind if legacy else "email"
            rows[kind] = ProjectAlertChannel(kind=kind, enabled=True,
                                             ciphertext=legacy.ciphertext if legacy else "")
    result = []
    for kind in CHANNELS:
        row = rows.get(kind)
        configured = bool(row and (kind == "email" or row.ciphertext))
        result.append({
            "kind": kind, "eligible": kind in eligible, "configured": configured,
            "enabled": configured and row.enabled,
            **{name: configured and default and getattr(row, name + "_enabled") is not False
               for name, default in defaults.items()},
        })
    return {"channels": result}


def _rules(data):
    if not RULES.keys() & data.keys():
        return {}
    if any(type(data.get(name)) is not bool for name in RULES):
        raise ValidationError({"detail": "Choose failure and recovery separately."})
    return {name: data[name] for name in RULES}


def _set_rules(project, owner, kind, rules):
    from .recovery_tasks import available
    from .tasks import owner_is_verified

    channels = ProjectAlertChannel.objects.filter(project=project, owner=owner)
    changes = {}
    for name, model in RULES.items():
        field = name + "_enabled"
        changes[field] = rules[name]
        if not rules[name]:
            # A rapid off/on must not resurrect a queued delivery of this type.
            status = FailureAlertOutbox.Status
            from .fanout_worker import _aggregate

            parent = FailureAlertOutbox if name == "failure" else RecoveryAlertOutbox
            pending = AlertChannelDelivery.objects.filter(
                channel_kind=kind, status__in=(status.PENDING, status.SENDING),
                **{name + "__project": project, name + "__owner": owner},
            )
            parents = parent.objects.select_for_update().filter(
                pk__in=pending.values(name + "_id"),
            ).order_by("pk")
            for alert in parents:
                if pending.filter(**{name: alert}).update(
                    status=status.SUPPRESSED, lease_id=None, lease_until=None, next_attempt_at=None,
                ) and alert.status != status.SUPPRESSED:
                    _aggregate(alert)
            parent.objects.filter(project=project, owner=owner, channel_kind=kind,
                                  status__in=(status.PENDING, status.SENDING)).update(
                status=status.SUPPRESSED, lease_id=None, lease_until=None, next_attempt_at=None,
            )
            continue
        pref, _ = model.objects.select_for_update().get_or_create(
            project=project, defaults={"owner": owner, "enabled": False},
        )
        if pref.owner_id != owner.pk or not owner_is_verified(pref):
            raise ValidationError({"detail": "A verified rule owner is required."})
        if not pref.enabled:
            if name == "recovery":
                if not available(project):
                    raise ValidationError({"detail": "Recovery alerts are unavailable."})
                pref.enabled_at = timezone.now()
            # Activate the producer without opting other channels in.
            channels.exclude(kind=kind).update(**{field: False})
            pref.enabled = True
            pref.save()
    return changes


def email_tests_allowed(project_id, owner_id):
    return not multi_mode(project_id) or ProjectAlertChannel.objects.filter(
        project_id=project_id, owner_id=owner_id, kind="email", enabled=True,
    ).exclude(failure_enabled=False).exists()


def _credentials(kind, data):
    try:
        if kind in PROVIDERS:
            target = provider_target(kind, data)
            validate_public_webhook_url(target["url"], resolve_dns=True)
            return target["url"], target["secret"]
        if kind == "slack" and set(data) == {"url"}:
            return validate_target(kind, data["url"], resolve_dns=True), ""
        if kind == "webhook" and set(data) == {"url", "secret"}:
            secret = data["secret"]
            if (isinstance(secret, str) and 32 <= len(secret) <= 256
                    and all(33 <= ord(char) <= 126 for char in secret)):
                return validate_target(kind, data["url"], resolve_dns=True), secret
    except (ValueError, DjangoValidationError):
        pass
    raise ValidationError({"detail": "Enter valid credentials for this notification channel."})


def _suppress_legacy_email(project_id, owner_id):
    # Legacy email rows had no generation; turning it back on cannot revive them.
    status = FailureAlertOutbox.Status
    for model in (FailureAlertOutbox, RecoveryAlertOutbox):
        model.objects.filter(
            project_id=project_id, owner_id=owner_id, channel_kind="email",
            channel_revision__isnull=True, status__in=(status.PENDING, status.SENDING),
        ).update(status=status.SUPPRESSED, lease_id=None, lease_until=None, next_attempt_at=None)


def _response(project, owner):
    return Response(_snapshot(project, owner), headers={"Cache-Control": "private, no-store"})


class ProjectAlertChannelsView(ControlPlaneAuthenticatedView):
    def _project(self, request, project_id):
        project, membership = get_project_membership(request.user, project_id)
        require_role(membership, AccountMembership.Role.OWNER)
        return project

    @extend_schema(operation_id="control_project_alert_channels_list", responses={200: dict})
    def get(self, request, project_id):
        return _response(self._project(request, project_id), request.user)


class ProjectAlertChannelKindView(ProjectAlertChannelsView):
    def _require_kind(self, kind):
        if kind not in CHANNELS:
            raise ValidationError({"detail": "Unknown notification channel."})

    @extend_schema(operation_id="control_project_alert_channel_retrieve", responses={200: dict})
    def get(self, request, project_id, kind):
        project = self._project(request, project_id)
        self._require_kind(kind)
        return _response(project, request.user)

    @extend_schema(request={"application/json": dict}, responses={200: dict})
    def put(self, request, project_id, kind):
        project = self._project(request, project_id)
        self._require_kind(kind)
        if kind == "email" or not isinstance(request.data, dict):
            raise ValidationError({"detail": "Provide credentials for this notification channel."})
        if kind not in eligible_channels(project):
            raise ValidationError({"detail": "This notification channel is unavailable."})
        rules = _rules(request.data)
        if not rules:
            require_active_alert_rule(project, request.user)
        url, secret = _credentials(kind, {k: v for k, v in request.data.items() if k not in RULES})
        revision = uuid.uuid4()
        try:
            encrypted = seal_channel(project.pk, revision, url, secret)
        except (ValueError, ImproperlyConfigured):
            raise ValidationError({"detail": "Notification encryption is unavailable."}) from None
        with transaction.atomic():
            project = lock_project_control_actor(
                request, project, minimum_role=AccountMembership.Role.OWNER,
            )
            if kind not in eligible_channels(project):
                raise ValidationError({"detail": "This notification channel is unavailable."})
            if not rules:
                require_active_alert_rule(project, request.user)
            _upgrade(project, request.user)
            changes = _set_rules(project, request.user, kind, rules) if rules else {}
            if rules and not ProjectAlertChannel.objects.filter(
                project=project, owner=request.user, kind=kind,
            ).exists():
                changes["enabled"] = True
            ProjectAlertChannel.objects.update_or_create(
                project=project, owner=request.user, kind=kind,
                defaults={"revision": revision, "ciphertext": encrypted, **changes},
            )
        return _response(project, request.user)

    @extend_schema(request={"application/json": dict}, responses={200: dict})
    def patch(self, request, project_id, kind):
        project = self._project(request, project_id)
        self._require_kind(kind)
        data = request.data
        if isinstance(data, dict) and (set(data) == RULES.keys() or (
            set(data) == {"remove"} and data["remove"] is True
        )):
            with transaction.atomic():
                project = lock_project_control_actor(
                    request, project, minimum_role=AccountMembership.Role.OWNER,
                )
                _upgrade(project, request.user)
                rows = ProjectAlertChannel.objects.filter(
                    project=project, owner=request.user, kind=kind,
                )
                if "remove" in data:
                    rows.delete()
                    ProjectNotificationChannel.objects.filter(
                        project=project, owner=request.user, kind=kind,
                    ).delete()
                    if kind == "email":
                        _suppress_legacy_email(project.pk, request.user.pk)
                else:
                    if kind not in eligible_channels(project) or (
                        kind != "email" and not rows.exists()
                    ):
                        raise ValidationError({"detail": "Channel unavailable."})
                    changes = _set_rules(project, request.user, kind, _rules(data))
                    if not rows.update(**changes):
                        ProjectAlertChannel.objects.create(
                            project=project, owner=request.user, kind=kind, enabled=True, **changes,
                        )
            return _response(project, request.user)
        if (not isinstance(request.data, dict) or set(request.data) != {"enabled"}
                or type(request.data["enabled"]) is not bool):
            raise ValidationError({"detail": "Provide a true or false enabled value."})
        enabled = request.data["enabled"]
        with transaction.atomic():
            project = lock_project_control_actor(
                request, project, minimum_role=AccountMembership.Role.OWNER,
            )
            if enabled:
                if kind not in eligible_channels(project):
                    raise ValidationError({"detail": "This notification channel is unavailable."})
                require_active_alert_rule(project, request.user)
            elif kind != "email" and not multi_mode(project.pk) and not (
                ProjectNotificationChannel.objects.filter(
                    project=project, owner=request.user, kind=kind,
                ).exists()
            ):
                return _response(project, request.user)
            _upgrade(project, request.user)
            if kind == "email":
                row, _ = ProjectAlertChannel.objects.get_or_create(
                    project=project, owner=request.user, kind=kind,
                )
            else:
                row = ProjectAlertChannel.objects.filter(
                    project=project, owner=request.user, kind=kind,
                ).first()
                if row is None or not row.ciphertext:
                    if enabled:
                        raise ValidationError({
                            "detail": "Save channel credentials before enabling it.",
                        })
                    return _response(project, request.user)
            if enabled != row.enabled:
                revision = uuid.uuid4()
                if enabled and row.ciphertext:
                    try:
                        plaintext = decrypt_secret(row.ciphertext, aad(project.pk, row.revision))
                        row.ciphertext = encrypt_secret(plaintext, aad(project.pk, revision))
                    except (ValueError, ImproperlyConfigured):
                        raise ValidationError({
                            "detail": "Save channel credentials again.",
                        }) from None
                if enabled or not row.ciphertext:
                    row.revision = revision
                row.enabled = enabled
                row.save(update_fields=["enabled", "revision", "ciphertext"])
                if kind == "email" and not enabled:
                    _suppress_legacy_email(project.pk, request.user.pk)
        return _response(project, request.user)
