"""Portal API with a separate, narrowly scoped bearer audience."""

import ipaddress
import re
import secrets
from datetime import timedelta
from hashlib import sha256
from urllib.parse import urlsplit
from uuid import UUID, uuid5

from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import AuthenticationFailed, NotFound, PermissionDenied, Throttled
from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle, SimpleRateThrottle, UserRateThrottle
from rest_framework.views import APIView

from apps.billing.enterprise_contracts import active_enterprise_contract
from apps.billing.workspace_entitlements import active_paid_subscriptions
from apps.controlplane.access import get_project_membership, require_role
from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.controlplane.models import AccountMembership, ControlToken, UserMFA, WorkspaceAuditEvent
from apps.destinations.models import EndpointMTLSCredential
from apps.destinations.reachability import require_reachable_destination
from apps.events.go_dashboard_replay import replay
from apps.events.go_history import GoHistoryUnavailable, _read, uses_go_history
from apps.ingress.models import EndpointDeliveryContract
from apps.security.mfa_policy import deferred_enrollment
from apps.security.saml_scope import _validated_saml_scope
from apps.webhooks.log_redaction import safe_text, safe_url
from apps.webhooks.models import Account, Endpoint, Event, Project
from apps.webhooks.serializers import EndpointSerializer

from .domain_edge import bind_domain_session, check_session_domain, domain_for_session, edge_context
from .models import (
    PortalBinding,
    PortalConfig,
    PortalLogo,
    PortalReplay,
    PortalSession,
    PortalSubscription,
)

SCOPES = (
    "events:read",
    "destinations:read",
    "destinations:write",
    "subscriptions:write",
    "events:replay",
    "test:send",
)
TOKEN = re.compile(r"whpor_[A-Za-z0-9_-]{43}")
EVENT_TYPE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,159}")
ROLE = AccountMembership.Role
MAX_PAGE = 50
STANDARD_BRAND_NAME = "Hookstride"
STANDARD_ACCENT_COLOR = "#4f46e5"


def origin(value):
    try:
        parsed = urlsplit(value)
        host = parsed.hostname
        if (
            parsed.scheme != "https"
            or not host
            or parsed.username
            or parsed.password
            or parsed.path
            or parsed.query
            or parsed.fragment
            or parsed.port not in (None, 443)
            or not re.fullmatch(r"[a-z0-9.-]+", host)
            or "." not in host
            or host.endswith(".")
            or value != f"https://{host}"
        ):
            raise ValueError
        try:
            ipaddress.ip_address(host)
        except ValueError:
            pass
        else:
            raise ValueError
        if any(
            not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", part)
            for part in host.split(".")
        ):
            raise ValueError
        if host.endswith((".localhost", ".local", ".internal", ".test", ".invalid")):
            raise ValueError
        return value
    except ValueError, TypeError:
        raise serializers.ValidationError("Use an exact public HTTPS hostname origin.") from None


class Strict(serializers.Serializer):
    def to_internal_value(self, data):
        if not hasattr(data, "keys") or set(data) - set(self.fields):
            raise serializers.ValidationError({"non_field_errors": ["Unexpected request fields."]})
        return super().to_internal_value(data)


def event_types(values):
    if len(set(values)) != len(values) or any(not EVENT_TYPE.fullmatch(v) for v in values):
        raise serializers.ValidationError("Use unique explicit event types.")
    return values


class PortalConfigInput(Strict):
    brand_name = serializers.CharField(max_length=120)
    accent_color = serializers.RegexField(r"^#[0-9a-fA-F]{6}$")
    origins = serializers.ListField(
        child=serializers.CharField(max_length=255), min_length=1, max_length=10
    )
    event_types = serializers.ListField(child=serializers.CharField(max_length=160), max_length=100)

    def validate_origins(self, values):
        values = [origin(v) for v in values]
        if len(set(values)) != len(values):
            raise serializers.ValidationError("Origins must be unique.")
        return values

    def validate_event_types(self, values):
        return event_types(values)

    def validate_brand_name(self, value):
        if any(ord(c) < 32 or ord(c) == 127 for c in value):
            raise serializers.ValidationError("Invalid brand name.")
        return value


class PortalBindingInput(Strict):
    destination_id = serializers.UUIDField()
    customer_reference = serializers.RegexField(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
    receiver_origins = serializers.ListField(
        child=serializers.CharField(max_length=255), max_length=10, required=False
    )

    def validate_receiver_origins(self, values):
        values = [origin(v) for v in values]
        if len(values) != len(set(values)):
            raise serializers.ValidationError("Origins must be unique.")
        return values


class PortalSessionInput(Strict):
    binding_id = serializers.UUIDField()
    origin = serializers.CharField(max_length=255)
    scopes = serializers.ListField(
        child=serializers.ChoiceField(choices=SCOPES), min_length=1, max_length=len(SCOPES)
    )
    ttl_seconds = serializers.IntegerField(min_value=60, max_value=3600, default=900)

    def validate_scopes(self, values):
        if len(set(values)) != len(values):
            raise serializers.ValidationError("Scopes must be unique.")
        return values

    def validate_origin(self, value):
        return origin(value)


class PortalSubscriptionInput(Strict):
    event_types = serializers.ListField(child=serializers.CharField(max_length=160), max_length=100)

    def validate_event_types(self, values):
        return event_types(values)


class PortalDestinationInput(Strict):
    url = serializers.URLField(max_length=500)

    def validate_url(self, value):
        parsed = urlsplit(value)
        if (
            parsed.scheme != "https"
            or parsed.query
            or parsed.fragment
            or parsed.username
            or parsed.password
            or parsed.port not in (None, 443)
        ):
            raise serializers.ValidationError("Use a credential-free HTTPS receiver URL.")
        origin(f"https://{parsed.hostname}")
        return value


class PortalTestInput(Strict):
    request_id = serializers.UUIDField()
    event_type = serializers.RegexField(EVENT_TYPE)


class PortalReplayInput(Strict):
    request_id = serializers.UUIDField()


def audit(project, token, action, subject, **metadata):
    WorkspaceAuditEvent.objects.create(
        account_id=project.account_id,
        actor_id=token.user_id,
        action="portal." + action,
        subject=str(subject),
        metadata={"project": str(project.pk), **metadata},
    )


def private(response):
    response["Cache-Control"] = "private, no-store"
    response["Referrer-Policy"] = "no-referrer"
    return response


def issuer_current(token, membership, project):
    if (
        not token.is_usable()
        or membership.user_id != token.user_id
        or membership.account_id != project.account_id
        or not membership.is_active
        or membership.role not in (ROLE.OWNER, ROLE.ADMIN)
    ):
        raise AuthenticationFailed("Invalid or expired portal grant.")
    if token.dashboard_without_mfa:
        if not deferred_enrollment(token.user):
            raise AuthenticationFailed("Invalid or expired portal grant.")
    elif (
        token.mfa_verified_at is None
        or not UserMFA.objects.filter(
            user_id=token.user_id,
            confirmed_at__isnull=False,
            confirmed_at__lte=token.mfa_verified_at,
        ).exists()
    ):
        raise AuthenticationFailed("Invalid or expired portal grant.")
    if token.login_method == ControlToken.LoginMethod.SAML:
        _validated_saml_scope(
            token, lock=True, account_id=project.account_id, membership_id=membership.pk
        )


def project_lock(project_id, account_id):
    get_object_or_404(Account.objects.select_for_update(), pk=account_id, is_active=True)
    return get_object_or_404(
        Project.objects.select_for_update(),
        pk=project_id,
        account_id=account_id,
        is_active=True,
        environment=Project.Environment.PRODUCTION,
    )


def merchant(request, project_id):
    project, member = get_project_membership(request.user, project_id)
    require_role(member, ROLE.ADMIN)
    project = project_lock(project.pk, project.account_id)
    member = get_object_or_404(AccountMembership.objects.select_for_update(), pk=member.pk)
    token = get_object_or_404(ControlToken.objects.select_for_update(), pk=request.auth.pk)
    issuer_current(token, member, project)
    return project, token


def white_label_available(project):
    """Use actual workspace purchase/contract authority, never a rollout flag or quote."""
    now = timezone.now()
    paid = active_paid_subscriptions(project.account_id, now=now).filter(
        Q(current_period_end__gt=now)
        | Q(plan_code="flex", current_period_end__isnull=True)
        | Q(plan_code="team", provider="manual", current_period_end__isnull=True)
    )
    return paid.exists() or active_enterprise_contract(project.account_id, now=now) is not None


def branding_data(config, paid):
    revision = None
    if paid:
        revision = PortalLogo.objects.filter(account_id=config.project.account_id).values_list(
            "revision", flat=True
        ).first()
    return {
        "logo_revision": str(revision) if revision else None,
        "brand_name": config.brand_name if paid else STANDARD_BRAND_NAME,
        "accent_color": config.accent_color if paid else STANDARD_ACCENT_COLOR,
        "white_label_available": paid,
    }


def config_data(config, paid):
    return {
        **branding_data(config, paid),
        "origins": config.origins,
        "event_types": config.event_types,
    }


def subscriptions(binding):
    return list(
        binding.subscription_rows.order_by("event_type").values_list("event_type", flat=True)
    )


def binding_data(binding):
    return {
        "id": str(binding.pk),
        "destination_id": str(binding.endpoint_id),
        "customer_reference": binding.customer_reference,
        "event_types": subscriptions(binding),
        "receiver_origins": binding.receiver_origins,
        "revoked_at": binding.revoked_at,
    }


class MerchantThrottle(UserRateThrottle):
    scope = "portal_merchant"
    rate = "120/min"


class PortalAddressThrottle(AnonRateThrottle):
    scope = "portal_address"
    rate = "600/min"


class PortalBindingThrottle(SimpleRateThrottle):
    scope = "portal_binding"
    rate = "120/min"

    def get_cache_key(self, request, view):
        return self.cache_format % {"scope": self.scope, "ident": str(request.portal_binding_id)}


class PortalWriteThrottle(PortalBindingThrottle):
    scope = "portal_write"
    rate = "30/min"


class MerchantView(ControlPlaneAuthenticatedView):
    throttle_classes = [MerchantThrottle]

    def finalize_response(self, request, response, *args, **kwargs):
        return private(super().finalize_response(request, response, *args, **kwargs))


class ConfigView(MerchantView):
    @extend_schema(responses=dict)
    @transaction.atomic
    def get(self, request, project_id):
        project, _ = merchant(request, project_id)
        config = get_object_or_404(PortalConfig, project=project)
        return Response(config_data(config, white_label_available(project)))

    @extend_schema(request=PortalConfigInput, responses=dict)
    @transaction.atomic
    def put(self, request, project_id):
        project, token = merchant(request, project_id)
        data = PortalConfigInput(data=request.data)
        data.is_valid(raise_exception=True)
        values = data.validated_data
        paid = white_label_available(project)
        if not paid and (
            values["brand_name"] != STANDARD_BRAND_NAME
            or values["accent_color"].lower() != STANDARD_ACCENT_COLOR
        ):
            raise PermissionDenied(
                {
                    "detail": "White-label branding requires an active paid plan.",
                    "code": "PLAN_FEATURE_REQUIRED",
                    "feature": "white_label_portal",
                },
            )
        if paid:
            config, _ = PortalConfig.objects.update_or_create(project=project, defaults=values)
        else:
            # A downgrade never deletes purchased branding configuration. Free
            # portals render standard branding; edits to origins/types still work.
            config, created = PortalConfig.objects.select_for_update().get_or_create(
                project=project,
                defaults={
                    **values,
                    "brand_name": STANDARD_BRAND_NAME,
                    "accent_color": STANDARD_ACCENT_COLOR,
                },
            )
            if not created:
                config.origins = values["origins"]
                config.event_types = values["event_types"]
                config.save(update_fields=["origins", "event_types"])
        # Removed origins and types must not silently resurrect on later re-add.
        PortalSession.objects.filter(
            binding__config=config, revoked_at__isnull=True, portaldomainsession__isnull=True
        ).exclude(
            origin__in=config.origins
        ).update(revoked_at=timezone.now())
        PortalSubscription.objects.filter(binding__config=config).exclude(
            event_type__in=config.event_types
        ).delete()
        audit(project, token, "configuration", project.pk)
        return Response(config_data(config, paid))


class BindingView(MerchantView):
    @extend_schema(request=PortalBindingInput, responses={201: dict, 409: dict})
    @transaction.atomic
    def post(self, request, project_id):
        project, token = merchant(request, project_id)
        config = get_object_or_404(PortalConfig, project=project)
        data = PortalBindingInput(data=request.data)
        data.is_valid(raise_exception=True)
        endpoint = get_object_or_404(
            Endpoint.objects.select_for_update(),
            project=project,
            pk=data.validated_data["destination_id"],
            is_active=True,
            transport=Endpoint.Transport.HTTP,
        )
        if PortalBinding.objects.filter(endpoint=endpoint).exists():
            return Response({"detail": "Destination has already been assigned."}, status=409)
        binding = PortalBinding.objects.create(
            config=config,
            endpoint=endpoint,
            customer_reference=data.validated_data["customer_reference"],
            receiver_origins=data.validated_data.get("receiver_origins", []),
        )
        audit(project, token, "binding.created", binding.pk)
        return Response(binding_data(binding), status=201)

    @extend_schema(responses=dict)
    @transaction.atomic
    def get(self, request, project_id):
        project, _ = merchant(request, project_id)
        rows = PortalBinding.objects.filter(
            config__project=project, endpoint__project=project
        ).order_by("pk")
        event_type = request.query_params.get("event_type")
        if event_type is not None:
            if not EVENT_TYPE.fullmatch(event_type):
                raise serializers.ValidationError("Invalid event type.")
            rows = rows.filter(
                revoked_at__isnull=True,
                endpoint__is_active=True,
                subscription_rows__event_type=event_type,
            )
        offset = page_offset(request)
        values = list(rows[offset : offset + MAX_PAGE + 1])
        return Response(
            {
                "results": [binding_data(v) for v in values[:MAX_PAGE]],
                "has_more": len(values) > MAX_PAGE,
            }
        )


class BindingDetailView(MerchantView):
    @extend_schema(request=None, responses={204: None})
    @transaction.atomic
    def delete(self, request, project_id, binding_id):
        project, token = merchant(request, project_id)
        binding = get_object_or_404(
            PortalBinding.objects.select_for_update(),
            config__project=project,
            endpoint__project=project,
            pk=binding_id,
        )
        if binding.revoked_at is None:
            binding.revoked_at = timezone.now()
            binding.save(update_fields=["revoked_at"])
            audit(project, token, "binding.revoked", binding.pk)
        return Response(status=204)


class SessionView(MerchantView):
    @extend_schema(responses=dict)
    @transaction.atomic
    def get(self, request, project_id):
        project, _ = merchant(request, project_id)
        rows = PortalSession.objects.filter(
            binding__config__project=project, binding__endpoint__project=project
        ).order_by("-created_at", "-pk")
        offset = page_offset(request)
        values = list(rows[offset : offset + MAX_PAGE + 1])
        return Response(
            {
                "results": [
                    {
                        "id": str(row.pk),
                        "binding_id": str(row.binding_id),
                        "scopes": row.scopes,
                        "origin": row.origin,
                        "created_at": row.created_at,
                        "expires_at": row.expires_at,
                        "revoked_at": row.revoked_at,
                    }
                    for row in values[:MAX_PAGE]
                ],
                "has_more": len(values) > MAX_PAGE,
            }
        )

    @extend_schema(request=PortalSessionInput, responses={201: dict})
    @transaction.atomic
    def post(self, request, project_id):
        project, token = merchant(request, project_id)
        data = PortalSessionInput(data=request.data)
        data.is_valid(raise_exception=True)
        value = data.validated_data
        binding = get_object_or_404(
            PortalBinding.objects.select_related("config").select_for_update(),
            pk=value["binding_id"],
            config__project=project,
            endpoint__project=project,
            endpoint__is_active=True,
            revoked_at__isnull=True,
        )
        domain = domain_for_session(project, value["origin"])
        if domain is None and value["origin"] not in binding.config.origins:
            raise PermissionDenied("Origin not approved for this project.")
        if "destinations:write" in value["scopes"] and not binding.receiver_origins:
            raise serializers.ValidationError(
                "Approve receiver origins before granting URL updates."
            )
        raw = "whpor_" + secrets.token_urlsafe(32)
        expires = min(token.expires_at, timezone.now() + timedelta(seconds=value["ttl_seconds"]))
        session = PortalSession.objects.create(
            binding=binding,
            issuer=token,
            token_digest=sha256(raw.encode("ascii")).hexdigest(),
            origin=value["origin"],
            scopes=value["scopes"],
            expires_at=expires,
        )
        bind_domain_session(session, domain)
        audit(
            project,
            token,
            "session.issued",
            session.pk,
            binding=str(binding.pk),
            scopes=session.scopes,
        )
        return Response(
            {"id": str(session.pk), "token": raw, "expires_at": expires, "scopes": session.scopes},
            status=201,
        )


class RevokeView(MerchantView):
    @extend_schema(request=None, responses={204: None})
    @transaction.atomic
    def delete(self, request, project_id, session_id):
        project, token = merchant(request, project_id)
        session = get_object_or_404(
            PortalSession.objects.select_for_update(),
            pk=session_id,
            binding__config__project=project,
            binding__endpoint__project=project,
        )
        if session.revoked_at is None:
            session.revoked_at = timezone.now()
            session.save(update_fields=["revoked_at"])
            audit(project, token, "session.revoked", session.pk)
        return Response(status=204)


def page_offset(request):
    try:
        value = int(request.query_params.get("offset", "0"))
        if not 0 <= value <= 100000:
            raise ValueError
        return value
    except ValueError:
        raise serializers.ValidationError("Invalid offset.") from None


def authenticate(request, scope=None):
    header = request.headers.get("Authorization", "")
    raw = header.removeprefix("Bearer ")
    if not TOKEN.fullmatch(raw) or not header.startswith("Bearer "):
        raise AuthenticationFailed("Invalid or expired portal grant.")
    value = sha256(raw.encode("ascii")).hexdigest()
    hint = (
        PortalSession.objects.filter(token_digest=value)
        .values("binding__config__project_id", "binding__config__project__account_id")
        .first()
    )
    if not hint:
        raise AuthenticationFailed("Invalid or expired portal grant.")
    project = project_lock(
        hint["binding__config__project_id"], hint["binding__config__project__account_id"]
    )
    session = get_object_or_404(
        PortalSession.objects.select_for_update().select_related("binding__config"),
        token_digest=value,
        binding__config__project=project,
    )
    binding = session.binding
    current = get_object_or_404(
        Endpoint.objects.select_for_update(),
        pk=binding.endpoint_id,
        project=project,
        is_active=True,
        transport=Endpoint.Transport.HTTP,
    )
    token = get_object_or_404(ControlToken.objects.select_for_update(), pk=session.issuer_id)
    member = get_object_or_404(
        AccountMembership.objects.select_for_update(),
        account_id=project.account_id,
        user_id=token.user_id,
        is_active=True,
    )
    issuer_current(token, member, project)
    domain_session = check_session_domain(request, project, session)
    if (
        session.revoked_at
        or binding.revoked_at
        or session.expires_at <= timezone.now()
        or (not domain_session and session.origin not in binding.config.origins)
        or request.headers.get("Origin") != session.origin
    ):
        raise AuthenticationFailed("Invalid or expired portal grant.")
    if scope and scope not in session.scopes:
        raise PermissionDenied("Portal grant lacks this permission.")
    if not getattr(request, "portal_rate_checked", False):
        request.portal_binding_id = binding.pk
        throttler = PortalBindingThrottle() if request.method == "GET" else PortalWriteThrottle()
        if not throttler.allow_request(request, None):
            raise Throttled(wait=throttler.wait())
        request.portal_rate_checked = True
    return project, binding, current, session, token


@extend_schema(auth=[{"portalBearer": []}])
class PortalView(APIView):
    authentication_classes = []
    throttle_classes = [PortalAddressThrottle]
    permission_classes = []

    def initial(self, request, *args, **kwargs):
        request.portal_edge_hostname = edge_context(request)
        return super().initial(request, *args, **kwargs)

    def get_authenticate_header(self, request):
        return "Bearer"

    def finalize_response(self, request, response, *args, **kwargs):
        response = private(super().finalize_response(request, response, *args, **kwargs))
        response["Vary"] = "Origin"
        # No state or data is returned by preflight. Actual reads/writes independently
        # authenticate a session and require its exact configured origin.
        try:
            allowed_origin = origin(request.headers.get("Origin", ""))
        except serializers.ValidationError:
            return response
        response["Access-Control-Allow-Origin"] = allowed_origin
        response["Access-Control-Allow-Headers"] = "Authorization, Content-Type"
        response["Access-Control-Allow-Methods"] = "GET, POST, PUT, PATCH, OPTIONS"
        return response

    def options(self, request, *args, **kwargs):
        return Response(status=204)


class PortalSessionView(PortalView):
    @extend_schema(responses=dict)
    @transaction.atomic
    def get(self, request):
        project, binding, _, session, _ = authenticate(request)
        return Response(
            {
                "id": str(session.pk),
                "expires_at": session.expires_at,
                "scopes": session.scopes,
                **branding_data(binding.config, white_label_available(project)),
            }
        )


class DestinationView(PortalView):
    @extend_schema(responses=dict)
    @transaction.atomic
    def get(self, request):
        _, binding, endpoint, _, _ = authenticate(request, "destinations:read")
        return Response(
            {
                "id": str(endpoint.pk),
                "name": safe_text(endpoint.name, limit=120),
                "url": safe_url(endpoint.url),
                "event_types": [
                    v for v in subscriptions(binding) if v in binding.config.event_types
                ],
                "allowed_event_types": binding.config.event_types,
            }
        )

    @extend_schema(request=PortalDestinationInput, responses=dict)
    @transaction.atomic
    def patch(self, request):
        project, binding, endpoint, session, token = authenticate(request, "destinations:write")
        data = PortalDestinationInput(data=request.data)
        data.is_valid(raise_exception=True)
        url = data.validated_data["url"]
        if f"https://{urlsplit(url).hostname}" not in binding.receiver_origins:
            raise PermissionDenied("Receiver origin not approved for this customer.")
        # Never redirect a destination with private transport credentials.
        if (
            EndpointMTLSCredential.objects.filter(endpoint=endpoint).exists()
            or EndpointDeliveryContract.objects.filter(endpoint=endpoint)
            .exclude(credential_ciphertext="")
            .exists()
        ):
            raise PermissionDenied(
                "Merchant-managed receiver credentials prevent delegated URL changes."
            )
        serializer = EndpointSerializer(endpoint, data={"url": url}, partial=True)
        serializer.is_valid(raise_exception=True)
        require_reachable_destination(project, url)
        updated = serializer.save()
        audit(project, token, "destination.updated", binding.pk, session=str(session.pk))
        return Response(
            {"id": str(updated.pk), "url": safe_url(updated.url), "configuration_saved": True}
        )


class SubscriptionsView(PortalView):
    @extend_schema(request=PortalSubscriptionInput, responses=dict)
    @transaction.atomic
    def put(self, request):
        project, binding, _, session, token = authenticate(request, "subscriptions:write")
        data = PortalSubscriptionInput(data=request.data)
        data.is_valid(raise_exception=True)
        values = data.validated_data["event_types"]
        if not set(values) <= set(binding.config.event_types):
            raise serializers.ValidationError("Choose approved event types.")
        binding.subscription_rows.all().delete()
        PortalSubscription.objects.bulk_create(
            [PortalSubscription(binding=binding, event_type=value) for value in values]
        )
        audit(project, token, "subscriptions.updated", binding.pk, session=str(session.pk))
        return Response({"event_types": values})


def event_row(raw, binding):
    try:
        if UUID(str(raw["endpoint"])) != binding.endpoint_id:
            raise GoHistoryUnavailable
        created = raw["created_at"]
        if isinstance(created, str):
            created = parse_datetime(created)
        if created is None or timezone.is_naive(created):
            raise GoHistoryUnavailable
        if created < binding.created_at:
            return None
        status, count = raw["status"], raw["attempt_count"]
        if (
            status
            not in (
                "pending",
                "delivering",
                "delivered",
                "failed",
                "held_for_credits",
                "expired_for_credits",
            )
            or type(count) is not int
            or not 0 <= count <= 100000
            or not isinstance(raw["event_type"], str)
        ):
            raise GoHistoryUnavailable
        delivered = raw.get("delivered_at")
        if isinstance(delivered, str):
            delivered = parse_datetime(delivered)
            if delivered is None:
                raise GoHistoryUnavailable
        if delivered is not None and timezone.is_naive(delivered):
            raise GoHistoryUnavailable
        return {
            "id": str(UUID(str(raw["id"]))),
            "event_type": safe_text(raw["event_type"], limit=160),
            "status": raw["status"],
            "attempt_count": raw["attempt_count"],
            "created_at": created,
            "delivered_at": delivered,
        }
    except KeyError, ValueError, TypeError, AttributeError:
        raise GoHistoryUnavailable from None


def django_events(binding):
    return (
        Event.objects.filter(endpoint_id=binding.endpoint_id, created_at__gte=binding.created_at)
        .values(
            "id", "endpoint", "event_type", "status", "attempt_count", "created_at", "delivered_at"
        )
        .order_by("-created_at", "-id")
    )


def event_detail(project, binding, event_id):
    if uses_go_history(project):
        raw = _read(project, f"events/{event_id}/", event=True)
        # Foreign destination gets the same absent response as an unknown UUID.
        if raw.get("endpoint") != str(binding.endpoint_id):
            raise NotFound()
    else:
        raw = django_events(binding).filter(pk=event_id).first()
        if raw is None:
            raise NotFound()
    row = event_row(raw, binding)
    if row is None or row["id"] != str(event_id):
        raise NotFound()
    return row


class EventsView(PortalView):
    @extend_schema(responses=dict, operation_id="control_v2_portal_events_list")
    @transaction.atomic
    def get(self, request):
        project, binding, _, _, _ = authenticate(request, "events:read")
        offset = page_offset(request)
        if uses_go_history(project):
            data = _read(
                project,
                "events/",
                {"endpoint": str(binding.endpoint_id), "limit": MAX_PAGE + 1, "offset": offset},
            )
            values = data.get("results")
            if not isinstance(values, list) or len(values) > MAX_PAGE + 1:
                raise GoHistoryUnavailable
        else:
            values = django_events(binding)[offset : offset + MAX_PAGE + 1]
        rows = [row for raw in values if (row := event_row(raw, binding)) is not None]
        return Response({"results": rows[:MAX_PAGE], "has_more": len(rows) > MAX_PAGE})


class EventView(PortalView):
    @extend_schema(responses=dict, operation_id="control_v2_portal_event_detail")
    @transaction.atomic
    def get(self, request, event_id):
        project, binding, _, _, _ = authenticate(request, "events:read")
        return Response(event_detail(project, binding, event_id))


class ReplayView(PortalView):
    @extend_schema(
        request=PortalReplayInput, responses={200: dict, 201: dict, 409: dict, 503: dict}
    )
    def post(self, request, event_id):
        data = PortalReplayInput(data=request.data)
        data.is_valid(raise_exception=True)
        request_id = data.validated_data["request_id"]
        # Durable idempotency binding survives uncertain Go confirmation.
        with transaction.atomic():
            project, binding, _, _, _ = authenticate(request, "events:replay")
            if not uses_go_history(project):
                return Response({"detail": "Replay authority is unavailable."}, status=503)
            event_detail(project, binding, event_id)
            intent, _ = PortalReplay.objects.get_or_create(
                binding=binding, request_id=request_id, defaults={"source_id": event_id}
            )
            if intent.source_id != event_id:
                return Response({"detail": "Request ID already used."}, status=409)
        with transaction.atomic():
            project, binding, _, session, token = authenticate(request, "events:replay")
            event_detail(project, binding, event_id)
            status, receipt = replay(project, event_id, uuid5(binding.pk, str(request_id)))
            audit(
                project,
                token,
                "event.replayed",
                event_id,
                session=str(session.pk),
                replay_id=receipt["id"],
                request_id=str(request_id),
            )
            return Response(receipt, status=status)


def dispatch_portal_test(project, endpoint, draft):
    """Use the separate reviewed keyless Studio authority; no project key fallback."""
    try:
        from apps.destinations.go_studio_session import UnconfirmedStudioCommand, _command
    except ImportError:
        return 503, {}
    try:
        _, capability = _command(project, endpoint)
        return _command(
            project,
            endpoint,
            generation=capability["generation"],
            draft=draft,
            quick=False,
        )
    except UnconfirmedStudioCommand, KeyError:
        return 503, {}


class TestDeliveryView(PortalView):
    @extend_schema(request=PortalTestInput, responses={202: dict, 409: dict, 429: dict, 503: dict})
    @transaction.atomic
    def post(self, request):
        project, binding, endpoint, session, token = authenticate(request, "test:send")
        data = PortalTestInput(data=request.data)
        data.is_valid(raise_exception=True)
        value = data.validated_data
        if (
            value["event_type"] not in subscriptions(binding)
            or value["event_type"] not in binding.config.event_types
        ):
            raise PermissionDenied("Choose a subscribed event type.")
        if not uses_go_history(project):
            return Response({"detail": "Live test authority is unavailable."}, status=503)
        draft = {
            "request_id": uuid5(binding.pk, "portal-test:" + str(value["request_id"])),
            "event_type": value["event_type"],
            "payload_json": '{"source":"customer_portal","test":true}',
        }
        status, receipt = dispatch_portal_test(project, endpoint, draft)
        if status == 429:
            return Response(
                {"detail": "Event allowance exhausted or test rate limited."}, status=429
            )
        if status == 409:
            return Response({"detail": "Request ID was used for a different test."}, status=409)
        if status not in (200, 201):
            return Response(
                {"detail": "Test confirmation unavailable. Retry the same request ID."}, status=503
            )
        audit(
            project,
            token,
            "test.sent",
            binding.pk,
            session=str(session.pk),
            event_id=receipt["id"],
            request_id=str(value["request_id"]),
        )
        return Response(
            {
                "id": receipt["id"],
                "request_id": str(value["request_id"]),
                "destination_id": str(endpoint.pk),
                "event_type": value["event_type"],
            },
            status=202,
        )
