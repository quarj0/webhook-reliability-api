"""Hookstride developer console: ingress features."""

from datetime import timedelta

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import IntegrityError, transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from django.views.decorators.http import require_POST
from rest_framework.exceptions import PermissionDenied

from apps.billing.ingress_capacity import lock_ingress_capacity, require_ingress_slot
from apps.billing.reference_capacity import get_or_create_binding
from apps.console.common import _console_action, _incoming_uuid, _render_console
from apps.events.go_history import uses_go_history
from apps.ingress.control_api import shopify_ingest_origin
from apps.ingress.models import (
    EventRoute,
    IncomingSource,
    ReferenceRegistrationKey,
    new_source_secret,
)
from apps.ingress.verification import valid_event_pattern, valid_match_path
from apps.webhooks.models import Endpoint


def _capacity_console_action(request, *, action):
    def guarded(project, membership, projects):
        try:
            return action(project, membership, projects)
        except PermissionDenied as exc:
            if not isinstance(exc.detail, dict) or exc.detail.get("code") not in (
                "PROJECT_SOURCE_LIMIT", "PROJECT_ROUTE_LIMIT",
                "PROJECT_REFERENCE_BINDING_LIMIT", "PROJECT_REGISTRATION_KEY_LIMIT",
            ):
                raise
            messages.error(request, str(exc.detail["detail"]))
            return redirect(f"/app/?project={project.pk}#connections")
    return _console_action(request, action=guarded)


@never_cache
@sensitive_post_parameters("signing_secret")
@login_required(login_url="console-login")
@require_POST
def create_incoming_source(request):
    if not settings.WEBHOOK_INGRESS_ENABLED:
        raise Http404

    @sensitive_variables("secret")
    def action(project, membership, projects):
        provider = request.POST.get("provider", "custom")
        routing = request.POST.get("routing", "rules")
        name = request.POST.get("name", "").strip()
        secret = request.POST.get("signing_secret", "")
        reference_path = request.POST.get("reference_path", "").strip()
        if provider == IncomingSource.Provider.SHOPIFY:
            return _render_console(
                request, project, membership, projects,
                error="Set up Shopify in the Go dashboard.",
            )
        if (
            provider not in IncomingSource.Provider.values
            or routing not in IncomingSource.Routing.values
            or not 1 <= len(name) <= 120
            or len(secret) > 255
            or len(reference_path) > 160
            or (reference_path and not valid_match_path(reference_path))
        ):
            return _render_console(
                request, project, membership, projects, error="Invalid source settings."
            )
        if (
            provider
            not in {IncomingSource.Provider.CUSTOM, IncomingSource.Provider.STRIPE}
            and not secret
        ):
            return _render_console(
                request,
                project,
                membership,
                projects,
                error="Enter the signing secret from the provider.",
            )
        if (
            provider == IncomingSource.Provider.STRIPE
            and secret
            and not secret.startswith("whsec_")
        ):
            return _render_console(
                request,
                project,
                membership,
                projects,
                error="Stripe's endpoint signing secret starts with whsec_.",
            )
        go_origin = shopify_ingest_origin(project)
        if uses_go_history(project) and not go_origin:
            return _render_console(
                request, project, membership, projects,
                error="Go ingress is temporarily unavailable. Use the dashboard when ready.",
            )
        if go_origin and (routing != IncomingSource.Routing.RULES or reference_path):
            return _render_console(
                request, project, membership, projects,
                error="Go-managed sources use event-rule routing.",
            )
        if go_origin and secret and len(secret) < 16:
            return _render_console(
                request, project, membership, projects,
                error="Enter a signing secret of at least 16 characters.",
            )
        destination_id = request.POST.get("default_destination", "").strip()
        destination = None
        if destination_id:
            destination = get_object_or_404(
                Endpoint,
                id=_incoming_uuid(destination_id),
                project=project,
                is_active=True,
            )
        with transaction.atomic():
            lock_ingress_capacity(project)
            if provider != IncomingSource.Provider.STRIPE or secret:
                require_ingress_slot(project, "source")
            if destination and routing == IncomingSource.Routing.RULES:
                require_ingress_slot(project, "route")
            source = IncomingSource.objects.create(
                project=project,
                name=name,
                provider=provider,
                routing=routing,
                signing_secret=secret or new_source_secret(),
                reference_path=reference_path,
                go_managed=bool(go_origin),
                # Stripe supplies whsec_ only after the generated URL is known.
                is_active=not (
                    provider == IncomingSource.Provider.STRIPE and not secret
                ),
            )
            if destination and routing == IncomingSource.Routing.RULES:
                EventRoute.objects.create(
                    source=source, endpoint=destination, event_pattern="*"
                )
        message = (
            (
                "Stripe source created but inactive. Copy its URL into Stripe, "
                "then paste the whsec_ signing secret here to activate it."
            )
            if (provider == IncomingSource.Provider.STRIPE and not secret)
            else "Connected. Your sender can now use its gateway URL."
        )
        if provider == IncomingSource.Provider.CUSTOM:
            return _render_console(
                request,
                project,
                membership,
                projects,
                secret={
                    "title": "Custom source signing secret",
                    "value": source.get_signing_secret(),
                },
            )
        messages.success(request, message)
        return redirect(f"/app/?project={project.id}#connections")

    return _capacity_console_action(request, action=action)


@never_cache
@sensitive_post_parameters("signing_secret")
@login_required(login_url="console-login")
@require_POST
def configure_incoming_source_secret(request):
    """Set a provider verification secret after its source URL exists."""
    if not settings.WEBHOOK_INGRESS_ENABLED:
        raise Http404

    @sensitive_variables("secret")
    def action(project, membership, projects):
        source = get_object_or_404(
            IncomingSource.objects.exclude(provider=IncomingSource.Provider.SHOPIFY),
            pk=_incoming_uuid(request.POST.get("source_id")),
            project=project,
        )
        secret = request.POST.get("signing_secret", "")
        if (
            source.provider == IncomingSource.Provider.CUSTOM
            or not secret
            or len(secret) > 255
        ):
            return _render_console(
                request,
                project,
                membership,
                projects,
                error="Enter the provider's webhook verification secret.",
            )
        if source.provider == IncomingSource.Provider.STRIPE and not secret.startswith(
            "whsec_"
        ):
            return _render_console(
                request,
                project,
                membership,
                projects,
                error="Stripe's endpoint signing secret starts with whsec_.",
            )
        if source.uses_go and len(secret) < 16:
            return _render_console(
                request, project, membership, projects,
                error="Enter a signing secret of at least 16 characters.",
            )
        with transaction.atomic():
            if lock_ingress_capacity(project):
                source = get_object_or_404(
                    IncomingSource.objects.select_for_update(), pk=source.pk, project=project,
                )
                if not source.is_active:
                    require_ingress_slot(project, "source")
            source.signing_secret = secret
            source.is_active = True
            source.save(update_fields=["signing_secret", "is_active", "updated_at"])
        messages.success(request, "Provider secret saved. Incoming source is active.")
        return redirect(f"/app/?project={project.id}#connections")

    return _capacity_console_action(request, action=action)


@never_cache
@login_required(login_url="console-login")
@require_POST
def create_incoming_route(request):
    if not settings.WEBHOOK_INGRESS_ENABLED:
        raise Http404

    def action(project, membership, projects):
        source = get_object_or_404(
            IncomingSource.objects.filter(go_managed=False).exclude(
                provider=IncomingSource.Provider.SHOPIFY,
            ),
            project=project,
            pk=_incoming_uuid(request.POST.get("source_id")),
            routing=IncomingSource.Routing.RULES,
        )
        endpoint = get_object_or_404(
            Endpoint,
            project=project,
            pk=_incoming_uuid(request.POST.get("endpoint_id")),
            is_active=True,
        )
        pattern = request.POST.get("event_pattern", "*").strip() or "*"
        path = request.POST.get("match_path", "").strip()
        value = request.POST.get("match_value", "").strip()
        if (
            len(pattern) > 160
            or not valid_event_pattern(pattern)
            or len(path) > 160
            or len(value) > 255
            or bool(path) != bool(value)
            or (path and not valid_match_path(path))
        ):
            return _render_console(
                request, project, membership, projects, error="Invalid routing rule."
            )
        try:
            with transaction.atomic():
                lock_ingress_capacity(project)
                require_ingress_slot(project, "route")
                EventRoute.objects.create(
                    source=source,
                    endpoint=endpoint,
                    event_pattern=pattern,
                    match_path=path,
                    match_value=value,
                )
        except IntegrityError:
            return _render_console(
                request,
                project,
                membership,
                projects,
                error="This rule already exists.",
            )
        messages.success(request, "Routing rule added.")
        return redirect(f"/app/?project={project.id}#connections")

    return _capacity_console_action(request, action=action)


@never_cache
@login_required(login_url="console-login")
@require_POST
def create_incoming_binding(request):
    if not settings.WEBHOOK_INGRESS_ENABLED:
        raise Http404

    def action(project, membership, projects):
        source = get_object_or_404(
            IncomingSource,
            project=project,
            pk=request.POST.get("source_id"),
            routing=IncomingSource.Routing.REFERENCE,
        )
        endpoint = get_object_or_404(
            Endpoint,
            project=project,
            pk=request.POST.get("endpoint_id"),
            is_active=True,
        )
        reference = request.POST.get("reference", "").strip()
        if not 1 <= len(reference) <= 255:
            return _render_console(
                request,
                project,
                membership,
                projects,
                error="Enter an event reference up to 255 characters.",
            )
        with transaction.atomic():
            binding, created = get_or_create_binding(
                source=source,
                reference=reference,
                defaults={"endpoint": endpoint},
            )
            if binding.endpoint_id != endpoint.id:
                return _render_console(
                    request,
                    project,
                    membership,
                    projects,
                    error="This reference is assigned to a different destination.",
                )
        messages.success(request, "Reference assigned.")
        return redirect(f"/app/?project={project.id}#connections")

    return _capacity_console_action(request, action=action)


@never_cache
@login_required(login_url="console-login")
@require_POST
def create_registration_key(request):
    if not settings.WEBHOOK_INGRESS_ENABLED:
        raise Http404

    def action(project, membership, projects):
        source = get_object_or_404(
            IncomingSource,
            pk=_incoming_uuid(request.POST.get("source_id")),
            project=project,
            is_active=True,
            routing=IncomingSource.Routing.REFERENCE,
        )
        endpoint = get_object_or_404(
            Endpoint,
            pk=_incoming_uuid(request.POST.get("endpoint_id")),
            project=project,
            is_active=True,
        )
        label = request.POST.get("name", "").strip()
        if not 1 <= len(label) <= 120:
            return _render_console(
                request,
                project,
                membership,
                projects,
                error="Name this integration key.",
            )
        _, raw = ReferenceRegistrationKey.issue(
            source=source,
            endpoint=endpoint,
            name=label,
            expires_at=timezone.now() + timedelta(days=90),
        )
        return _render_console(
            request,
            project,
            membership,
            projects,
            secret={
                "title": "Destination registration key",
                "value": raw,
                "note": (
                    "Store this key only on the selected application's backend. "
                    "It can register references for this destination only."
                ),
            },
        )

    return _capacity_console_action(request, action=action)


@never_cache
@login_required(login_url="console-login")
@require_POST
def revoke_registration_key(request):
    if not settings.WEBHOOK_INGRESS_ENABLED:
        raise Http404

    def action(project, membership, projects):
        key = get_object_or_404(
            ReferenceRegistrationKey,
            pk=_incoming_uuid(request.POST.get("key_id")),
            source__project=project,
        )
        key.is_active = False
        key.save(update_fields=["is_active"])
        messages.success(request, "Application registration key revoked.")
        return redirect(f"/app/?project={project.id}#connections")

    return _capacity_console_action(request, action=action)
