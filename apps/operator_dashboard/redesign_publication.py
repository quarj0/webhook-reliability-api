"""Opt-in, explicitly approved public writes, separate from private incident records."""

import hashlib
import json

from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers
from rest_framework.exceptions import APIException, ValidationError
from rest_framework.response import Response

from apps.support.api import safe_text

from . import status_provider
from .desk import StaffOpsView, audit
from .models import OpsIncident, OpsMaintenance, OpsStatusPublication
from .redesign_operations import _input, _supervisor


class PublicationConflict(APIException):
    status_code = 409
    default_detail = "Publication or record changed. Check the current status before retrying."


class PublicationUnavailable(APIException):
    status_code = 503
    default_detail = "This component is not configured for public status publishing."


class PublicationUncertain(APIException):
    status_code = 503
    default_detail = "Publication is unconfirmed. Verify it in Better Stack before retrying."


class IncidentPublicationInput(serializers.Serializer):
    version = serializers.IntegerField(min_value=1, max_value=2147483647)
    publicTitle = serializers.CharField(max_length=160, required=False)
    publicMessage = serializers.CharField(max_length=2000)
    impact = serializers.ChoiceField(choices=("degraded", "downtime", "resolved"))

    def validate(self, attrs):
        required = {"version", "publicMessage", "impact"}
        if "publicTitle" in attrs:
            required.add("publicTitle")
        if set(self.initial_data) != required:
            raise ValidationError("Invalid incident publication fields.")
        return attrs


class MaintenancePublicationInput(serializers.Serializer):
    action = serializers.ChoiceField(choices=("schedule", "complete"))
    publicTitle = serializers.CharField(max_length=160, required=False)
    publicMessage = serializers.CharField(max_length=2000, required=False)

    def validate(self, attrs):
        keys = {"action", "publicTitle", "publicMessage"} if attrs["action"] == "schedule" else {
            "action"
        }
        if set(self.initial_data) != keys:
            raise ValidationError("Invalid maintenance publication fields.")
        return attrs


def _projection(revision):
    return {
        "publicationState": revision.state if revision else "unpublished",
        "publicVersion": (
            revision.version
            if revision and revision.state == OpsStatusPublication.State.CONFIRMED
            else None
        ),
        "publicConfirmedAt": revision.confirmed_at if revision else None,
    }


def _resource(target, impact):
    return [{"status_page_resource_id": target.resource_id, "status": impact}]


def _request(kind, item, target, previous, value):
    if kind == "incident":
        if item.version != value["version"]:
            raise PublicationConflict
        if ("publicTitle" in value) == bool(previous):
            raise ValidationError("A public title is required only for the first publication.")
        resolved = item.status == OpsIncident.Status.RESOLVED
        if resolved != (value["impact"] == "resolved") or (resolved and not previous):
            raise ValidationError("Public impact must match the incident's resolution state.")
        payload = {
            "message": safe_text(value["publicMessage"]),
            "notify_subscribers": False,
            "affected_resources": _resource(target, value["impact"]),
        }
        if not previous:
            payload.update(title=safe_text(value["publicTitle"]), report_type="manual")
        return ("update" if previous else "create"), payload

    if value["action"] == "schedule":
        if previous or item.completed_at or item.window_start <= timezone.now():
            raise PublicationConflict("Only a future, unpublished window can be scheduled.")
        return "create", {
            "title": safe_text(value["publicTitle"]),
            "message": safe_text(value["publicMessage"]),
            "report_type": "maintenance",
            "notify_subscribers": False,
            "starts_at": item.window_start.isoformat(),
            "ends_at": item.window_end.isoformat(),
            "affected_resources": _resource(target, "maintenance"),
        }
    if (
        not previous or not item.completed_at
        or not item.window_start < item.completed_at <= timezone.now()
    ):
        raise PublicationConflict("Record completion of the active window before public closure.")
    return "complete", {"ends_at": min(item.completed_at, item.window_end).isoformat()}


class OpsPublicStatusView(StaffOpsView):
    def get(self, request, record_id, kind):
        model = OpsIncident if kind == "incident" else OpsMaintenance
        get_object_or_404(model, pk=record_id)
        latest = OpsStatusPublication.objects.filter(kind=kind, record_id=record_id).order_by(
            "-version"
        ).first()
        return Response(_projection(latest))

    def post(self, request, record_id, kind):
        _supervisor(request)
        model = OpsIncident if kind == "incident" else OpsMaintenance
        form = IncidentPublicationInput if kind == "incident" else MaintenancePublicationInput
        value = _input(form, request)
        version = value["version"] if kind == "incident" else (
            1 if value["action"] == "schedule" else 2
        )
        # Store only the intent digest, not a second copy of separately approved public prose.
        digest = hashlib.sha256(
            json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        # Commit the attempt fence before any external call. A lost acknowledgement
        # or process interruption must never trigger another undocumented POST retry.
        with transaction.atomic(durable=True):
            item = get_object_or_404(model.objects.select_for_update(), pk=record_id)
            attempts = OpsStatusPublication.objects.filter(kind=kind, record_id=record_id)
            latest = attempts.order_by("-version").first()
            if latest and version <= latest.version:
                if (
                    version == latest.version and latest.request_digest == digest
                    and latest.state == OpsStatusPublication.State.CONFIRMED
                ):
                    return Response(_projection(latest))
                raise PublicationConflict
            if latest and latest.state != OpsStatusPublication.State.CONFIRMED:
                raise PublicationConflict("Check the previous attempt in Better Stack first.")
            try:
                target = status_provider.publication_target(item.component)
            except status_provider.PublicationUnavailable:
                raise PublicationUnavailable from None
            if latest and (latest.page_id, latest.resource_id) != (
                target.page_id, target.resource_id
            ):
                raise PublicationConflict("The public status target changed.")
            operation, payload = _request(kind, item, target, latest, value)
            attempt = attempts.create(
                kind=kind, record_id=record_id, version=version, actor_id=request.user.pk,
                request_digest=digest, page_id=target.page_id, resource_id=target.resource_id,
            )
            audit(request.user, item, f"{kind}.publication_attempted")
        try:
            report_id = status_provider.deliver(
                target, report_id=latest.report_id if latest else None,
                operation=operation, payload=payload,
            )
        except status_provider.PublicationUncertain:
            OpsStatusPublication.objects.filter(pk=attempt.pk).update(
                state=OpsStatusPublication.State.UNCERTAIN,
            )
            raise PublicationUncertain from None
        with transaction.atomic():
            attempt.state = OpsStatusPublication.State.CONFIRMED
            attempt.report_id = report_id
            attempt.confirmed_at = timezone.now()
            attempt.save(update_fields=["state", "report_id", "confirmed_at"])
            audit(request.user, item, f"{kind}.publication_confirmed")
        return Response(_projection(attempt))
