"""Hookstride developer console: destinations features."""

import json

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models.deletion import ProtectedError
from django.http import Http404, HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_POST
from rest_framework.exceptions import PermissionDenied

from apps.console.common import _console_action, _incoming_uuid, _render_console
from apps.ingress.models import EndpointDeliveryContract
from apps.ingress.serializers import EndpointDeliveryContractSerializer
from apps.webhooks.models import Endpoint
from apps.webhooks.serializers import EndpointCreateSerializer, EndpointSerializer


@never_cache
@login_required(login_url="console-login")
@require_POST
def create_endpoint(request):
    def action(project, membership, projects):
        serializer = EndpointCreateSerializer(
            data={
                "name": request.POST.get("name", "").strip(),
                "url": request.POST.get("url", "").strip(),
            }
        )
        if not serializer.is_valid():
            errors = []
            for key, details in serializer.errors.items():
                errors.extend(f"{key}: {detail}" for detail in details)
            return _render_console(
                request, project, membership, projects, error=" ".join(errors)
            )
        try:
            endpoint = serializer.save(project=project)
        except PermissionDenied as exc:
            return _render_console(
                request, project, membership, projects, error=str(exc.detail["detail"]),
            )
        return _render_console(
            request,
            project,
            membership,
            projects,
            secret={
                "title": "Webhook signing secret",
                "value": endpoint.signing_secret,
                "note": "Save this secret if you want to verify incoming webhook signatures.",
            },
        )

    return _console_action(request, action=action)


@never_cache
@login_required(login_url="console-login")
@require_POST
def update_endpoint(request):
    """Manage an existing destination without ever disclosing its signing secret."""

    def action(project, membership, projects):
        endpoint = get_object_or_404(
            Endpoint,
            pk=_incoming_uuid(request.POST.get("endpoint_id")),
            project=project, transport=Endpoint.Transport.HTTP,
        )
        serializer = EndpointSerializer(
            endpoint,
            data={
                "name": request.POST.get("name", "").strip(),
                "url": request.POST.get("url", "").strip(),
            },
            partial=True,
        )
        if not serializer.is_valid():
            errors = "; ".join(
                f"{field}: {', '.join(map(str, values))}"
                for field, values in serializer.errors.items()
            )
            return _render_console(
                request,
                project,
                membership,
                projects,
                error=errors[:300] or "Invalid destination.",
            )
        serializer.save()
        messages.success(request, "Destination updated.")
        return redirect(f"/app/?project={project.pk}#destinations")

    return _console_action(request, action=action)


@never_cache
@login_required(login_url="console-login")
@require_POST
def set_endpoint_status(request):
    """Pause or resume an endpoint. A paused endpoint cannot accept new events."""

    def action(project, membership, projects):
        state = request.POST.get("state")
        if state not in ("active", "paused"):
            return HttpResponseForbidden("Invalid destination state.")
        endpoint = get_object_or_404(
            Endpoint,
            pk=_incoming_uuid(request.POST.get("endpoint_id")),
            project=project, transport=Endpoint.Transport.HTTP,
        )
        serializer = EndpointSerializer(
            endpoint, data={"is_active": state == "active"}, partial=True,
        )
        serializer.is_valid(raise_exception=True)
        try:
            endpoint = serializer.save()
        except PermissionDenied as exc:
            messages.error(request, str(exc.detail["detail"]))
            return redirect(f"/app/?project={project.pk}#destinations")
        messages.success(
            request,
            "Destination enabled." if endpoint.is_active else "Destination paused.",
        )
        return redirect(f"/app/?project={project.pk}#destinations")

    return _console_action(request, action=action)


@never_cache
@login_required(login_url="console-login")
@require_POST
def delete_endpoint(request):
    """Hard-delete unused destinations only; preserve event and routing history."""

    def action(project, membership, projects):
        with transaction.atomic():
            endpoint = get_object_or_404(
                Endpoint.objects.select_for_update(),
                pk=_incoming_uuid(request.POST.get("endpoint_id")),
                project=project, transport=Endpoint.Transport.HTTP,
            )
            try:
                endpoint.delete()
            except ProtectedError:
                messages.error(
                    request,
                    "This destination has existing events or routing references. "
                    "Pause it instead to preserve delivery history.",
                )
                return redirect(f"/app/?project={project.pk}#destinations")
        messages.success(request, "Unused destination deleted.")
        return redirect(f"/app/?project={project.pk}#destinations")

    return _console_action(request, action=action)


@never_cache
@sensitive_post_parameters("credential")
@login_required(login_url="console-login")
@require_POST
def configure_destination_delivery(request):
    if not settings.WEBHOOK_INGRESS_ENABLED:
        raise Http404

    def action(project, membership, projects):
        endpoint_id = _incoming_uuid(request.POST.get("endpoint_id"))
        endpoint = get_object_or_404(
            Endpoint, pk=endpoint_id, project=project, transport=Endpoint.Transport.HTTP,
        )
        raw_mapping = request.POST.get("field_map", "{}").strip() or "{}"
        if len(raw_mapping) > 4096:
            return _render_console(
                request,
                project,
                membership,
                projects,
                error="Field mapping is too large.",
            )
        try:
            mapping = json.loads(raw_mapping)
        except ValueError, TypeError:
            return _render_console(
                request,
                project,
                membership,
                projects,
                error="Enter a valid JSON mapping.",
            )
        data = {
            "payload_format": request.POST.get("payload_format", "envelope"),
            "field_map": mapping,
            "auth_mode": request.POST.get("auth_mode", "signed"),
        }
        if request.POST.get("credential"):
            data["credential"] = request.POST["credential"]
        with transaction.atomic():
            # Serialize concurrent updates and ensure this tenant owns the destination.
            endpoint = Endpoint.objects.select_for_update().get(pk=endpoint.id)
            contract = EndpointDeliveryContract.objects.filter(
                endpoint=endpoint
            ).first()
            serializer = EndpointDeliveryContractSerializer(
                instance=contract, data=data, partial=True
            )
            if not serializer.is_valid():
                errors = "; ".join(
                    f"{name}: {', '.join(map(str, values))}"
                    for name, values in serializer.errors.items()
                )
                return _render_console(
                    request,
                    project,
                    membership,
                    projects,
                    error=errors[:300] or "Invalid destination settings.",
                )
            serializer.save(endpoint=endpoint)
        messages.success(request, "Destination delivery settings saved.")
        return redirect(f"/app/?project={project.id}#destinations")

    return _console_action(request, action=action)
