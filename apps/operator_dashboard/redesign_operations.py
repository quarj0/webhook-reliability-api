"""Private incident and maintenance records; public publication is separate."""

from django.db import transaction
from django.db.models import Max, Prefetch
from django.utils import timezone
from rest_framework import serializers
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.response import Response

from apps.support.api import redact_stored_text, safe_text

from .desk import StaffOpsView, audit, page
from .models import OpsIncident, OpsIncidentUpdate, OpsMaintenance, OpsStatusPublication


class ExactInput(serializers.Serializer):
    def validate(self, attrs):
        if set(self.initial_data) != set(self.fields):
            raise ValidationError("Invalid fields for this operation.")
        return attrs


class CreateIncident(ExactInput):
    id = serializers.UUIDField()
    title = serializers.CharField(max_length=160)
    component = serializers.CharField(max_length=120)
    severity = serializers.ChoiceField(choices=OpsIncident.Severity.values)
    message = serializers.CharField(max_length=2000)


class UpdateIncident(ExactInput):
    version = serializers.IntegerField(min_value=1, max_value=2147483647)
    status = serializers.ChoiceField(choices=OpsIncident.Status.values)
    message = serializers.CharField(max_length=2000)


class CreateMaintenance(ExactInput):
    id = serializers.UUIDField()
    title = serializers.CharField(max_length=160)
    component = serializers.CharField(max_length=120)
    windowStart = serializers.DateTimeField()
    windowEnd = serializers.DateTimeField()
    message = serializers.CharField(max_length=2000)

    def validate(self, attrs):
        super().validate(attrs)
        if attrs["windowEnd"] <= attrs["windowStart"]:
            raise ValidationError({"windowEnd": "End time must be after the start time."})
        return attrs


class CompleteMaintenance(ExactInput):
    status = serializers.ChoiceField(choices=("completed",))


def _supervisor(request):
    if not request.user.is_superuser:
        raise PermissionDenied("Only an Ops supervisor may change operational records.")


def _input(serializer, request):
    result = serializer(data=request.data)
    result.is_valid(raise_exception=True)
    return result.validated_data


def _public_versions(kind, ids):
    return dict(
        OpsStatusPublication.objects.filter(
            kind=kind, record_id__in=ids, state=OpsStatusPublication.State.CONFIRMED,
        ).values("record_id").annotate(version=Max("version")).values_list("record_id", "version")
    )


def _incident(item, updates, public_version=None):
    ordered = list(updates)
    return {
        "id": str(item.pk),
        "title": redact_stored_text(item.title),
        "severity": item.severity,
        "status": item.status,
        "source": "ops_console",
        "component": redact_stored_text(item.component),
        "publishedToStatusPage": public_version is not None,
        "publicVersion": public_version,
        "startedAt": item.started_at,
        "version": item.version,
        "updates": [
            {
                "id": str(update.pk),
                "status": update.status,
                "message": redact_stored_text(update.message),
                "time": update.created_at,
                "actor": f"Operator #{update.actor_id}",
            }
            for update in reversed(ordered[:20])
        ],
        "updates_truncated": len(ordered) > 20,
    }


def _maintenance(item, public_version=None):
    state = "scheduled"
    if item.completed_at:
        state = "completed"
    elif item.window_start <= timezone.now():
        state = "in_progress"
    return {
        "id": str(item.pk),
        "title": redact_stored_text(item.title),
        "component": redact_stored_text(item.component),
        "windowStart": item.window_start,
        "windowEnd": item.window_end,
        "message": redact_stored_text(item.message),
        "status": state,
        "publishedToStatusPage": public_version is not None,
        "publicVersion": public_version,
    }


def _updates():
    return OpsIncidentUpdate.objects.order_by("-created_at", "-pk")


class OpsIncidentsView(StaffOpsView):
    def get(self, request):
        records, next_page = page(
            OpsIncident.objects.order_by("-started_at", "-pk").prefetch_related(
                Prefetch("updates", queryset=_updates()[:21], to_attr="recent_updates"),
            ),
            request,
        )
        public = _public_versions("incident", [item.pk for item in records])
        return Response(
            {
                "incidents": [
                    _incident(item, item.recent_updates, public.get(item.pk)) for item in records
                ],
                "next_page": next_page,
            }
        )

    def post(self, request):
        _supervisor(request)
        data = _input(CreateIncident, request)
        data["title"] = safe_text(data["title"])
        data["component"] = safe_text(data["component"])
        message = safe_text(data.pop("message"))
        pk = data.pop("id")
        with transaction.atomic():
            item, created = OpsIncident.objects.get_or_create(pk=pk, defaults=data)
            if created:
                OpsIncidentUpdate.objects.create(
                    incident=item,
                    actor_id=request.user.pk,
                    status=item.status,
                    message=message,
                )
                audit(request.user, item, "incident.created")
            else:
                first = item.updates.order_by("pk").first()
                if (
                    any(getattr(item, key) != value for key, value in data.items())
                    or not first
                    or first.message != message
                    or first.actor_id != request.user.pk
                ):
                    return Response({"detail": "Incident identifier already used."}, status=409)
        return Response(_incident(
            item, _updates().filter(incident=item)[:21],
            _public_versions("incident", [item.pk]).get(item.pk),
        ))


class OpsIncidentView(StaffOpsView):
    def post(self, request, incident_id):
        _supervisor(request)
        data = _input(UpdateIncident, request)
        with transaction.atomic():
            item = OpsIncident.objects.select_for_update().filter(pk=incident_id).first()
            if item is None:
                raise NotFound("Incident not found.")
            if data["version"] != item.version:
                return Response({"detail": "Incident changed. Reload before saving."}, status=409)
            if item.status == OpsIncident.Status.RESOLVED:
                return Response({"detail": "Resolved incidents cannot be updated."}, status=409)
            item.status = data["status"]
            item.version += 1
            item.save(update_fields=["status", "version"])
            OpsIncidentUpdate.objects.create(
                incident=item,
                actor_id=request.user.pk,
                status=item.status,
                message=safe_text(data["message"]),
            )
            audit(request.user, item, "incident.updated")
        return Response(_incident(
            item, _updates().filter(incident=item)[:21],
            _public_versions("incident", [item.pk]).get(item.pk),
        ))


class OpsMaintenanceView(StaffOpsView):
    def get(self, request):
        records, next_page = page(OpsMaintenance.objects.order_by("-window_start", "-pk"), request)
        public = _public_versions("maintenance", [item.pk for item in records])
        return Response({
            "maintenance": [_maintenance(item, public.get(item.pk)) for item in records],
            "next_page": next_page,
        })

    def post(self, request):
        _supervisor(request)
        data = _input(CreateMaintenance, request)
        pk = data.pop("id")
        data["window_start"], data["window_end"] = data.pop("windowStart"), data.pop("windowEnd")
        for name in ("title", "component", "message"):
            data[name] = safe_text(data[name])
        with transaction.atomic():
            item, created = OpsMaintenance.objects.get_or_create(pk=pk, defaults=data)
            if created:
                audit(request.user, item, "maintenance.scheduled")
            elif any(getattr(item, name) != value for name, value in data.items()):
                return Response({"detail": "Maintenance identifier already used."}, status=409)
        return Response(_maintenance(item, _public_versions("maintenance", [item.pk]).get(item.pk)))


class OpsMaintenanceDetailView(StaffOpsView):
    def post(self, request, maintenance_id):
        _supervisor(request)
        _input(CompleteMaintenance, request)
        with transaction.atomic():
            item = OpsMaintenance.objects.select_for_update().filter(pk=maintenance_id).first()
            if item is None:
                raise NotFound("Maintenance window not found.")
            if item.completed_at is None:
                item.completed_at = timezone.now()
                item.save(update_fields=["completed_at"])
                audit(request.user, item, "maintenance.completed")
        return Response(_maintenance(item, _public_versions("maintenance", [item.pk]).get(item.pk)))
