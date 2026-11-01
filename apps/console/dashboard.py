"""A small, session-based developer console for first-time setup."""

import hashlib
import json
import uuid
from datetime import timedelta

from django import forms
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.db.models.deletion import ProtectedError
from django.http import Http404, HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from django.views.decorators.http import require_http_methods, require_POST
from rest_framework.exceptions import ValidationError

from apps.accounts.services import register_account
from apps.controlplane.models import (
    AccountMembership,
    ProjectSubscription,
    WorkspaceAuditEvent,
)
from apps.controlplane.serializers import (
    ProjectCreateSerializer,
    RegistrationSerializer,
)
from apps.ingress.models import (
    EndpointDeliveryContract,
    EventRoute,
    IncomingSource,
    ReferenceBinding,
    ReferenceRegistrationKey,
    new_source_secret,
)
from apps.ingress.serializers import EndpointDeliveryContractSerializer
from apps.ingress.verification import valid_event_pattern, valid_match_path
from apps.webhooks.models import APIKey, Endpoint, Event, Project
from apps.webhooks.serializers import EndpointCreateSerializer, EndpointSerializer
from apps.webhooks.tasks import deliver_event
from apps.webhooks.usage import (
    EventQuotaExceeded,
    consume_event_quota,
    get_current_usage,
)
from apps.workspaces.access import ROLE_LEVEL


class SignUpForm(forms.Form):
    email = forms.EmailField(max_length=150)
    password = forms.CharField(widget=forms.PasswordInput, strip=False)
    account_name = forms.CharField(max_length=120, label="Workspace name")
    project_name = forms.CharField(
        max_length=120, initial="Production", widget=forms.HiddenInput
    )

    def clean(self):
        cleaned = super().clean()
        if self.errors:
            return cleaned
        serializer = RegistrationSerializer(data=cleaned)
        if not serializer.is_valid():
            for field, errors in serializer.errors.items():
                for error in errors if isinstance(errors, list) else [errors]:
                    self.add_error(field if field in self.fields else None, str(error))
            return cleaned
        return serializer.validated_data


class SignInForm(forms.Form):
    email = forms.EmailField(max_length=150)
    password = forms.CharField(widget=forms.PasswordInput, strip=False)


def _auth_limited(request, category: str, email: str, limit: int) -> bool:
    # Use REMOTE_ADDR rather than trusting user-controlled forwarded headers.
    identity = f"{request.META.get('REMOTE_ADDR', '')}:{email.lower()}"
    digest = hashlib.sha256(identity.encode()).hexdigest()
    key = f"console-auth:{category}:{digest}"
    if cache.get(key, 0) >= limit:
        return True
    if not cache.add(key, 1, timeout=900):
        try:
            cache.incr(key)
        except (ValueError, NotImplementedError):
            cache.set(key, cache.get(key, 0) + 1, timeout=900)
    return False


def _login_page(request, *, signup: bool, form=None, error=""):
    template = "dashboard/auth.html"
    form = form or (SignUpForm() if signup else SignInForm())
    return render(request, template, {"signup": signup, "form": form, "error": error})


@never_cache
@sensitive_post_parameters("password")
@require_http_methods(["GET", "POST"])
def sign_up(request):
    if request.user.is_authenticated:
        return redirect("console")
    if request.method == "GET":
        return _login_page(request, signup=True)
    form = SignUpForm(request.POST)
    if _auth_limited(request, "register", request.POST.get("email", ""), 5):
        return _login_page(request, signup=True, form=form, error="Please try again later.")
    if not form.is_valid():
        return _login_page(request, signup=True, form=form)
    try:
        user = register_account(form.cleaned_data)
    except ValidationError as exc:
        detail = exc.detail
        if isinstance(detail, dict):
            for field, errors in detail.items():
                for err in errors if isinstance(errors, list) else [errors]:
                    form.add_error(field if field in form.fields else None, str(err))
            return _login_page(request, signup=True, form=form)
        return _login_page(request, signup=True, form=form, error="Could not create account.")
    login(request, user, backend="django.contrib.auth.backends.ModelBackend")
    return redirect("console")


@never_cache
@sensitive_post_parameters("password")
@require_http_methods(["GET", "POST"])
def sign_in(request):
    if request.user.is_authenticated:
        return redirect("console")
    if request.method == "GET":
        return _login_page(request, signup=False)
    form = SignInForm(request.POST)
    if _auth_limited(request, "login", request.POST.get("email", ""), 12):
        return _login_page(request, signup=False, form=form, error="Please try again later.")
    if not form.is_valid():
        return _login_page(request, signup=False, form=form)
    user = authenticate(
        request,
        username=form.cleaned_data["email"].lower(),
        password=form.cleaned_data["password"],
    )
    if user is None or not user.is_active:
        return _login_page(
            request, signup=False, form=form, error="Incorrect email or password."
        )
    login(request, user)
    return redirect("console")


@require_POST
def sign_out(request):
    logout(request)
    return redirect("docs")


def _projects(user):
    return (
        Project.objects.select_related("account")
        .filter(
            is_active=True,
            account__is_active=True,
            account__memberships__user=user,
            account__memberships__is_active=True,
        )
        .distinct()
        .order_by("account__name", "name")
    )


# The active workspace project belongs to this browser session, not to a global
# account preference. Always revalidate membership before using a remembered ID.
SELECTED_PROJECT_SESSION_KEY = "console_selected_project_id"


def _select_project(request):
    projects = _projects(request.user)
    explicit_id = request.POST.get("project_id") or request.GET.get("project")
    selected_id = explicit_id or request.session.get(SELECTED_PROJECT_SESSION_KEY)
    project = None
    if selected_id:
        try:
            project_uuid = uuid.UUID(str(selected_id))
        except (ValueError, AttributeError, TypeError) as exc:
            if explicit_id:
                raise Http404("Project not found.") from exc
        else:
            project = projects.filter(pk=project_uuid).first()
            if project is None and explicit_id:
                # Explicit cross-workspace requests must never silently switch
                # to a different project or expose its data.
                raise Http404("Project not found.")

    # A remembered project may have been removed, deactivated or revoked.
    # Fall back only for stale session state, never an explicit project ID.
    if project is None:
        project = projects.first()
    if project is None:
        request.session.pop(SELECTED_PROJECT_SESSION_KEY, None)
        raise Http404("Project not found.")

    membership = get_object_or_404(
        AccountMembership, account=project.account, user=request.user, is_active=True
    )
    current_id = str(project.pk)
    if request.session.get(SELECTED_PROJECT_SESSION_KEY) != current_id:
        request.session[SELECTED_PROJECT_SESSION_KEY] = current_id
    return project, membership, projects


def _may_write(membership):
    return ROLE_LEVEL[membership.role] >= ROLE_LEVEL[AccountMembership.Role.DEVELOPER]


def _render_console(request, project, membership, projects, *, secret=None, error=""):
    endpoints = list(Endpoint.objects.filter(project=project).order_by("-created_at")[:40])
    if settings.WEBHOOK_INGRESS_ENABLED:
        contracts = {
            item.endpoint_id: item
            for item in EndpointDeliveryContract.objects.filter(endpoint__project=project)
        }
        for endpoint in endpoints:
            endpoint.ui_delivery_contract = contracts.get(endpoint.id)
            endpoint.ui_mapping_json = json.dumps(
                contracts[endpoint.id].field_map, indent=2
            ) if endpoint.id in contracts else "{}"
    keys = list(APIKey.objects.filter(project=project).order_by("-created_at")[:20])
    events = list(
        Event.objects.select_related("endpoint")
        .filter(endpoint__project=project)
        .order_by("-created_at")[:15]
    )
    active_keys = APIKey.objects.filter(
        project=project, is_active=True, revoked_at__isnull=True
    ).filter(Q(expires_at__isnull=True) | Q(expires_at__gt=timezone.now())).count()
    ready_endpoints = [endpoint for endpoint in endpoints if endpoint.is_active]
    usage = get_current_usage(project)
    base_url = request.build_absolute_uri("/").rstrip("/")
    sample_endpoint = ready_endpoints[0] if ready_endpoints else None
    command = ""
    if sample_endpoint:
        payload = json.dumps(
            {
                "endpoint": str(sample_endpoint.id),
                "event_type": "booking.confirmed",
                "payload": {"booking_id": "BK-1042", "status": "confirmed"},
            },
            separators=(",", ":"),
        )
        command = (
            f"curl -X POST '{base_url}/api/v1/events/' \\\n"
            '  -H "Authorization: Bearer $API_KEY" \\\n'
            "  -H 'Content-Type: application/json' \\\n"
            f"  -d '{payload}'"
        )
    sources = (
        list(IncomingSource.objects.filter(project=project).order_by("-created_at")[:30])
        if settings.WEBHOOK_INGRESS_ENABLED else []
    )
    rules = (
        list(EventRoute.objects.select_related("source", "endpoint").filter(
            source__project=project
        ).order_by("-created_at")[:40])
        if settings.WEBHOOK_INGRESS_ENABLED else []
    )
    bindings = (
        list(ReferenceBinding.objects.select_related("source", "endpoint").filter(
            source__project=project
        ).order_by("-created_at")[:40])
        if settings.WEBHOOK_INGRESS_ENABLED else []
    )
    reference_keys = (
        list(ReferenceRegistrationKey.objects.select_related("source", "endpoint").filter(
            source__project=project
        ).order_by("-created_at")[:30])
        if settings.WEBHOOK_INGRESS_ENABLED else []
    )
    return render(
        request,
        "dashboard/index.html",
        {
            "project": project,
            "projects": projects,
            "membership": membership,
            "can_write": _may_write(membership),
            "can_send_test": (
                ROLE_LEVEL[membership.role] >= ROLE_LEVEL[AccountMembership.Role.CONTRIBUTOR]
            ),
            "can_manage_projects": (
                ROLE_LEVEL[membership.role] >= ROLE_LEVEL[AccountMembership.Role.ADMIN]
            ),
            "endpoints": endpoints,
            "ready_endpoints": ready_endpoints,
            "keys": keys,
            "events": events,
            "active_keys": active_keys,
            "usage": usage,
            "secret": secret,
            "error": error,
            "command": command,
            "ingress_enabled": settings.WEBHOOK_INGRESS_ENABLED,
            "sources": sources,
            "rules": rules,
            "bindings": bindings,
            "reference_keys": reference_keys,
            "sample_endpoint": sample_endpoint,
            "base_url": base_url,
        },
    )


@never_cache
@login_required(login_url="console-login")
@require_http_methods(["GET"])
def console(request):
    project, membership, projects = _select_project(request)
    return _render_console(request, project, membership, projects)


def _console_action(
    request, *, action, minimum_role=AccountMembership.Role.DEVELOPER
):
    project, membership, projects = _select_project(request)
    if ROLE_LEVEL[membership.role] < ROLE_LEVEL[minimum_role]:
        return HttpResponseForbidden("Insufficient permissions.")
    return action(project, membership, projects)


@never_cache
@login_required(login_url="console-login")
@require_POST
def create_project(request):
    project, membership, projects = _select_project(request)
    if ROLE_LEVEL[membership.role] < ROLE_LEVEL[AccountMembership.Role.ADMIN]:
        return HttpResponseForbidden("Insufficient permissions.")
    serializer = ProjectCreateSerializer(
        data={
            "account_id": str(project.account_id),
            "name": request.POST.get("name", "").strip(),
        }
    )
    if not serializer.is_valid():
        return _render_console(
            request, project, membership, projects, error="Enter a valid project name."
        )
    data = serializer.validated_data
    if Project.objects.filter(account=project.account, slug=data["slug"]).exists():
        return _render_console(
            request, project, membership, projects, error="This project already exists."
        )
    try:
        with transaction.atomic():
            created = Project.objects.create(
                account=project.account,
                name=data["name"],
                slug=data["slug"],
                monthly_event_quota=settings.CONTROL_DEFAULT_EVENT_QUOTA,
            )
            ProjectSubscription.objects.create(
                project=created,
                provider=ProjectSubscription.Provider.DIRECT,
                plan_code="free",
                status=ProjectSubscription.Status.ACTIVE,
            )
    except IntegrityError:
        return _render_console(
            request, project, membership, projects, error="This project already exists."
        )
    messages.success(request, "Project created.")
    return redirect(f"/app/?project={created.id}")



# An explicit duration allows the operator to choose without exposing an
# unbounded server-configurable lifetime. Zero means no expiration and is an
# intentional user selection, never the default.
KEY_EXPIRY_DAYS = {0, 7, 30, 90, 180, 365, 730, 1095}


def _key_expiry(request, *, default=None):
    submitted = request.POST.get("expires_days")
    if submitted is None and default is not None:
        days = default
    else:
        try:
            days = int(submitted if submitted is not None else 90)
        except (ValueError, TypeError):
            raise ValueError("Choose a valid key lifetime.") from None
    if days not in KEY_EXPIRY_DAYS:
        raise ValueError("Choose a valid key lifetime.")
    return None if days == 0 else timezone.now() + timedelta(days=days)


def _key_audit(project, user, key, action):
    WorkspaceAuditEvent.objects.create(
        account=project.account,
        actor=user,
        action=action,
        subject=str(key.pk),
        metadata={"project_id": str(project.pk), "name": key.name,
                  "masked_key": key.masked_key},
    )


@never_cache
@login_required(login_url="console-login")
@require_POST
def create_key(request):
    def action(project, membership, projects):
        name = request.POST.get("name", "").strip()
        if not 1 <= len(name) <= 120:
            return _render_console(
                request, project, membership, projects,
                error="Enter an API key name (up to 120 characters)."
            )
        try:
            expires_at = _key_expiry(
                request, default=settings.CONTROL_API_KEY_DEFAULT_EXPIRY_DAYS,
            )
        except ValueError as exc:
            return _render_console(
                request, project, membership, projects, error=str(exc)
            )
        with transaction.atomic():
            key, raw_key = APIKey.issue(project=project, name=name)
            if expires_at:
                key.expires_at = expires_at
                key.save(update_fields=["expires_at"])
            _key_audit(project, request.user, key, "api_key.created")
        return _render_console(
            request, project, membership, projects,
            secret={"title": "Your API key", "value": raw_key},
        )

    return _console_action(request, action=action)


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
        endpoint = serializer.save(project=project)
        return _render_console(
            request, project, membership, projects,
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
            Endpoint, pk=_incoming_uuid(request.POST.get("endpoint_id")), project=project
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
                request, project, membership, projects,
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
            Endpoint, pk=_incoming_uuid(request.POST.get("endpoint_id")), project=project
        )
        endpoint.is_active = state == "active"
        endpoint.save(update_fields=["is_active", "updated_at"])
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
                pk=_incoming_uuid(request.POST.get("endpoint_id")), project=project,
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
@login_required(login_url="console-login")
@require_POST
def send_test_event(request):
    def action(project, membership, projects):
        endpoint = get_object_or_404(
            Endpoint, id=request.POST.get("endpoint_id"), project=project, is_active=True
        )
        try:
            with transaction.atomic():
                consume_event_quota(project)
                event = Event.objects.create(
                    endpoint=endpoint,
                    event_type="webhook.test",
                    payload={"message": "Hello from Hookstride!"},
                )
                transaction.on_commit(
                    lambda: deliver_event.delay(str(event.id)), robust=True
                )
        except EventQuotaExceeded:
            return _render_console(
                request, project, membership, projects, error="Monthly event limit reached."
            )
        messages.success(request, "Test event queued. Check its delivery status below.")
        return redirect(f"/app/?project={project.id}#activity")

    return _console_action(
        request, action=action, minimum_role=AccountMembership.Role.CONTRIBUTOR
    )


@never_cache
@login_required(login_url="console-login")
@require_POST
def revoke_key(request):
    def action(project, membership, projects):
        key = get_object_or_404(APIKey, id=request.POST.get("key_id"), project=project)
        if key.is_active:
            key.revoke()
        messages.success(request, "API key revoked.")
        return redirect(f"/app/?project={project.id}#keys")

    return _console_action(request, action=action)




@never_cache
@login_required(login_url="console-login")
@require_POST
def rotate_key(request):
    def action(project, membership, projects):
        try:
            expiry = _key_expiry(request)
        except ValueError as exc:
            return _render_console(request, project, membership, projects, error=str(exc))
        with transaction.atomic():
            old_key = get_object_or_404(
                APIKey.objects.select_for_update(),
                pk=request.POST.get("key_id"), project=project,
                is_active=True, revoked_at__isnull=True,
            )
            if old_key.expires_at and old_key.expires_at <= timezone.now():
                return _render_console(
                    request, project, membership, projects,
                    error="Expired keys cannot be rotated. Create a new key instead.",
                )
            new_key, raw_key = APIKey.issue(project=project, name=old_key.name)
            new_key.expires_at = expiry
            new_key.save(update_fields=["expires_at"])
            old_key.revoke()
            _key_audit(project, request.user, old_key, "api_key.rotated")
            _key_audit(project, request.user, new_key, "api_key.created")
        return _render_console(
            request, project, membership, projects,
            secret={
                "title": "Replacement API key", "value": raw_key,
                "note": "The previous key was revoked immediately. Update your applications.",
            },
        )

    return _console_action(request, action=action)


@never_cache
@login_required(login_url="console-login")
@require_POST
def delete_key(request):
    def action(project, membership, projects):
        with transaction.atomic():
            key = get_object_or_404(
                APIKey.objects.select_for_update(),
                pk=request.POST.get("key_id"), project=project,
            )
            # Preserve the deletion event without keeping an active key record.
            _key_audit(project, request.user, key, "api_key.deleted")
            key.delete()
        messages.success(request, "API key deleted permanently.")
        return redirect(f"/app/?project={project.id}#keys")

    return _console_action(request, action=action)


@never_cache
@login_required(login_url="console-login")
@require_http_methods(["GET"])
def event_details(request, event_id):
    project, membership, projects = _select_project(request)
    event = get_object_or_404(
        Event.objects.select_related("endpoint").prefetch_related("attempts"),
        id=event_id,
        endpoint__project=project,
    )
    return render(
        request,
        "dashboard/event.html",
        {
            "event": event,
            "project": project,
            "projects": projects,
            "payload_json": json.dumps(event.payload, indent=2),
        },
    )


def _incoming_uuid(value):
    try:
        return uuid.UUID(str(value))
    except (ValueError, TypeError, AttributeError) as exc:
        raise Http404("Invalid resource ID.") from exc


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
        if (provider not in IncomingSource.Provider.values
                or routing not in IncomingSource.Routing.values
                or not 1 <= len(name) <= 120 or len(secret) > 255
                or len(reference_path) > 160
                or (reference_path and not valid_match_path(reference_path))):
            return _render_console(
                request, project, membership, projects, error="Invalid source settings."
            )
        if (
            provider not in {IncomingSource.Provider.CUSTOM, IncomingSource.Provider.STRIPE}
            and not secret
        ):
            return _render_console(
                request, project, membership, projects,
                error="Enter the signing secret from the provider."
            )
        if (
            provider == IncomingSource.Provider.STRIPE
            and secret
            and not secret.startswith("whsec_")
        ):
            return _render_console(
                request, project, membership, projects,
                error="Stripe's endpoint signing secret starts with whsec_.",
            )
        destination_id = request.POST.get("default_destination", "").strip()
        destination = None
        if destination_id:
            destination = get_object_or_404(
                Endpoint, id=_incoming_uuid(destination_id), project=project, is_active=True
            )
        with transaction.atomic():
            source = IncomingSource.objects.create(
                project=project, name=name, provider=provider, routing=routing,
                signing_secret=secret or new_source_secret(),
                reference_path=reference_path,
                # Stripe supplies whsec_ only after the generated URL is known.
                is_active=not (provider == IncomingSource.Provider.STRIPE and not secret),
            )
            if destination and routing == IncomingSource.Routing.RULES:
                EventRoute.objects.create(
                    source=source, endpoint=destination, event_pattern="*"
                )
        message = ("Stripe source created but inactive. Copy its URL into Stripe, "
                   "then paste the whsec_ signing secret here to activate it.") if (
                       provider == IncomingSource.Provider.STRIPE and not secret
                   ) else "Connected. Your sender can now use its gateway URL."
        if provider == IncomingSource.Provider.CUSTOM:
            return _render_console(
                request, project, membership, projects,
                secret={"title": "Custom source signing secret",
                        "value": source.get_signing_secret()},
            )
        messages.success(request, message)
        return redirect(f"/app/?project={project.id}#connections")
    return _console_action(request, action=action)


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
            IncomingSource,
            pk=_incoming_uuid(request.POST.get("source_id")),
            project=project,
        )
        secret = request.POST.get("signing_secret", "")
        if (source.provider == IncomingSource.Provider.CUSTOM
                or not secret or len(secret) > 255):
            return _render_console(
                request, project, membership, projects,
                error="Enter the provider's webhook verification secret.",
            )
        if (source.provider == IncomingSource.Provider.STRIPE
                and not secret.startswith("whsec_")):
            return _render_console(
                request, project, membership, projects,
                error="Stripe's endpoint signing secret starts with whsec_.",
            )
        source.signing_secret = secret
        source.is_active = True
        source.save(update_fields=["signing_secret", "is_active", "updated_at"])
        messages.success(request, "Provider secret saved. Incoming source is active.")
        return redirect(f"/app/?project={project.id}#connections")

    return _console_action(request, action=action)


@never_cache
@login_required(login_url="console-login")
@require_POST
def create_incoming_route(request):
    if not settings.WEBHOOK_INGRESS_ENABLED:
        raise Http404
    def action(project, membership, projects):
        source = get_object_or_404(
            IncomingSource, project=project,
            pk=_incoming_uuid(request.POST.get("source_id")),
            routing=IncomingSource.Routing.RULES,
        )
        endpoint = get_object_or_404(
            Endpoint, project=project,
            pk=_incoming_uuid(request.POST.get("endpoint_id")),
            is_active=True,
        )
        pattern = request.POST.get("event_pattern", "*").strip() or "*"
        path = request.POST.get("match_path", "").strip()
        value = request.POST.get("match_value", "").strip()
        if (len(pattern) > 160 or not valid_event_pattern(pattern)
                or len(path) > 160 or len(value) > 255
                or bool(path) != bool(value)
                or (path and not valid_match_path(path))):
            return _render_console(
                request, project, membership, projects, error="Invalid routing rule."
            )
        try:
            with transaction.atomic():
                EventRoute.objects.create(
                    source=source, endpoint=endpoint, event_pattern=pattern,
                    match_path=path, match_value=value,
                )
        except IntegrityError:
            return _render_console(
                request, project, membership, projects, error="This rule already exists."
            )
        messages.success(request, "Routing rule added.")
        return redirect(f"/app/?project={project.id}#connections")
    return _console_action(request, action=action)


@never_cache
@login_required(login_url="console-login")
@require_POST
def create_incoming_binding(request):
    if not settings.WEBHOOK_INGRESS_ENABLED:
        raise Http404
    def action(project, membership, projects):
        source = get_object_or_404(
            IncomingSource, project=project, pk=request.POST.get("source_id"),
            routing=IncomingSource.Routing.REFERENCE,
        )
        endpoint = get_object_or_404(
            Endpoint, project=project, pk=request.POST.get("endpoint_id"),
            is_active=True,
        )
        reference = request.POST.get("reference", "").strip()
        if not 1 <= len(reference) <= 255:
            return _render_console(
                request, project, membership, projects,
                error="Enter an event reference up to 255 characters."
            )
        with transaction.atomic():
            binding, created = ReferenceBinding.objects.get_or_create(
                source=source, reference=reference,
                defaults={"endpoint": endpoint},
            )
            if binding.endpoint_id != endpoint.id:
                return _render_console(
                    request, project, membership, projects,
                    error="This reference is assigned to a different destination."
                )
        messages.success(request, "Reference assigned.")
        return redirect(f"/app/?project={project.id}#connections")
    return _console_action(request, action=action)


@never_cache
@login_required(login_url="console-login")
@require_POST
def create_registration_key(request):
    if not settings.WEBHOOK_INGRESS_ENABLED:
        raise Http404

    def action(project, membership, projects):
        source = get_object_or_404(
            IncomingSource, pk=_incoming_uuid(request.POST.get("source_id")),
            project=project, is_active=True, routing=IncomingSource.Routing.REFERENCE,
        )
        endpoint = get_object_or_404(
            Endpoint, pk=_incoming_uuid(request.POST.get("endpoint_id")),
            project=project, is_active=True,
        )
        label = request.POST.get("name", "").strip()
        if not 1 <= len(label) <= 120:
            return _render_console(
                request, project, membership, projects,
                error="Name this integration key."
            )
        _, raw = ReferenceRegistrationKey.issue(
            source=source, endpoint=endpoint, name=label,
            expires_at=timezone.now() + timedelta(days=90),
        )
        return _render_console(
            request, project, membership, projects,
            secret={
                "title": "Destination registration key",
                "value": raw,
                "note": (
                    "Store this key only on the selected application's backend. "
                    "It can register references for this destination only."
                ),
            },
        )
    return _console_action(request, action=action)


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
            Endpoint, pk=endpoint_id, project=project
        )
        raw_mapping = request.POST.get("field_map", "{}").strip() or "{}"
        if len(raw_mapping) > 4096:
            return _render_console(
                request, project, membership, projects, error="Field mapping is too large."
            )
        try:
            mapping = json.loads(raw_mapping)
        except (ValueError, TypeError):
            return _render_console(
                request, project, membership, projects, error="Enter a valid JSON mapping."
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
            contract = EndpointDeliveryContract.objects.filter(endpoint=endpoint).first()
            serializer = EndpointDeliveryContractSerializer(
                instance=contract, data=data, partial=True
            )
            if not serializer.is_valid():
                errors = "; ".join(
                    f"{name}: {', '.join(map(str, values))}"
                    for name, values in serializer.errors.items()
                )
                return _render_console(
                    request, project, membership, projects,
                    error=errors[:300] or "Invalid destination settings.",
                )
            serializer.save(endpoint=endpoint)
        messages.success(request, "Destination delivery settings saved.")
        return redirect(f"/app/?project={project.id}#destinations")

    return _console_action(request, action=action)
