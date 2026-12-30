"""Short-lived, revocable customer access to one existing HTTP destination."""

import base64
import hashlib
import json
import re
import secrets
from datetime import timedelta
from urllib.parse import urlsplit
from uuid import uuid4

import dns.exception
import dns.name
import dns.resolver
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import SimpleRateThrottle, UserRateThrottle
from rest_framework.views import APIView

from apps.billing.enterprise_contracts import active_enterprise_contract
from apps.billing.ingress_capacity import require_ingress_slot
from apps.billing.models import PortalDomainTerm
from apps.billing.plan_policy import CUSTOMER_PORTAL_PLANS
from apps.billing.workspace_entitlements import effective_resource_plan, lock_workspace
from apps.controlplane.access import get_project_membership, require_role
from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.controlplane.models import AccountMembership, ControlToken, UserMFA
from apps.ingress.models import EventRoute, IncomingSource
from apps.ingress.route_lifecycle import _guard_last_route, _touch, _validate_runtime
from apps.ingress.source_lifecycle import _authorize_locked
from apps.security.mfa_policy import deferred_enrollment
from apps.security.saml_domains import PSL, normalized_domain
from apps.security.saml_scope import _validated_saml_scope
from apps.webhooks.models import Endpoint, Project

from . import go_studio_session as studio
from .models import PortalBrand, PortalSession

CACHE = {"Cache-Control": "private, no-store"}
DEFAULT = {"name": "Hookstride", "accent": "#6366f1", "logo": ""}
LABEL = "_hookstride-portal."
PROOF_PREFIX = "hookstride-portal="
VERIFICATION_TTL = timedelta(days=30)


def plan(workspace):
    return "custom" if active_enterprise_contract(workspace) else effective_resource_plan(workspace)


def require_portal(workspace):
    tier = plan(workspace)
    if tier not in CUSTOMER_PORTAL_PLANS:
        raise PermissionDenied("Customer Portal requires Flex or higher.")
    return tier


def domain_access(workspace, tier):
    now = timezone.now()
    return tier in ("team", "custom") or (
        tier == "flex"
        and PortalDomainTerm.objects.filter(
            workspace_id=workspace,
            valid_from__lte=now,
            valid_until__gt=now,
            revoked_at=None,
        ).exists()
    )


def ownership_record(brand):
    return {
        "type": "TXT",
        "name": LABEL + brand.hostname,
        "value": PROOF_PREFIX + str(brand.challenge),
        # The resolver validates name and value; no TTL is required.
        "ttl": None,
    }


def branding(workspace, tier):
    brand = PortalBrand.objects.filter(workspace_id=workspace).first()
    data = {**DEFAULT, "hostname": "", "verified": False}
    if brand and tier in CUSTOMER_PORTAL_PLANS:
        data.update(name=brand.name, accent=brand.accent, logo=brand.logo)
        if brand.hostname and domain_access(workspace, tier):
            record = ownership_record(brand)
            data.update(
                hostname=brand.hostname,
                proof=record["value"],
                dns_records=[record],
                verified=bool(brand.verified_until and brand.verified_until > timezone.now()),
                verification_expires_at=brand.verified_until,
                routing_status="merchant_proxy_required",
            )
    return data


class BrandingInput(serializers.Serializer):
    name = serializers.RegexField(r"^[^\x00-\x1f<>]{1,64}\Z")
    accent = serializers.RegexField(r"^#[0-9a-fA-F]{6}\Z")
    logo = serializers.CharField(allow_blank=True, max_length=90000)
    hostname = serializers.CharField(allow_blank=True, max_length=245)

    def validate_logo(self, value):
        if not value:
            return ""
        try:
            if value.startswith("data:image/png;base64,"):
                raw = base64.b64decode(value.split(",", 1)[1], validate=True)
                if (
                    raw.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR")
                    and len(raw) <= 65536
                    and all(0 < int.from_bytes(raw[i : i + 4], "big") <= 1024 for i in (16, 20))
                ):
                    return value
        except ValueError:
            pass
        raise ValidationError("Use a PNG up to 64 KB and 1024 × 1024 pixels.")

    def validate_hostname(self, value):
        if not value:
            return ""
        try:
            host = normalized_domain(value)
            if len(host) <= 234 and PSL(host).subdomain:
                return host
        except ValueError:
            pass
        raise ValidationError("Enter a subdomain such as hooks.example.com.")


def verified(host, challenge):
    name = dns.name.from_text(LABEL + host + ".")
    try:
        answer = dns.resolver.Resolver().resolve(name, "TXT", lifetime=3, search=False)
        expected = (PROOF_PREFIX + str(challenge)).encode()
        return (
            answer.canonical_name == name
            and answer.rrset.name == name
            and any(b"".join(record.strings) == expected for record in answer)
        )
    except dns.exception.DNSException, OSError, AttributeError:
        return False


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def eligible_routes(project):
    return (
        EventRoute.objects.filter(
            endpoint__project=project,
            source__project=project,
            source__routing="rules",
            source__is_active=True,
            match_path="",
            match_value="",
            condition_pattern="",
            conditions={},
            is_source_default=False,
        )
        .select_related("source")
        .exclude(event_pattern__contains="*")
        .exclude(event_pattern="")
        .order_by("pk")
    )


def scope(endpoint, rows):
    return digest(
        json.dumps(
            [
                str(endpoint.project_id),
                str(endpoint.project.account_id),
                str(endpoint.pk),
                str(endpoint.project.django_admission_epoch),
                endpoint.url,
                [
                    (str(row.pk), str(row.source_id), row.event_pattern, row.is_active)
                    for row in rows
                ],
            ]
        )
    )


class AdminThrottle(UserRateThrottle):
    scope = "portal-management"
    rate = "30/min"


def authorize(request, pk, *, lock=False):
    studio._require_dashboard_session(request)
    if request.auth.purpose:
        raise PermissionDenied()
    project, member = get_project_membership(request.user, pk)
    require_role(member, AccountMembership.Role.ADMIN)
    if project.environment != "production":
        raise Http404
    if lock:
        lock_workspace(project.account_id, require_active=True)
        project = get_object_or_404(
            Project.objects.select_for_update(no_key=True),
            pk=pk,
            account_id=project.account_id,
            is_active=True,
            environment="production",
        )
        _authorize_locked(request, project)
        member.refresh_from_db()
        require_role(member, AccountMembership.Role.ADMIN)
    require_portal(project.account_id)
    return project


class PortalAdmin(ControlPlaneAuthenticatedView):
    throttle_classes = [AdminThrottle]

    @extend_schema(responses={200: dict})
    def get(self, request, project_id):
        project = authorize(request, project_id)
        tier = plan(project.account_id)
        destinations = Endpoint.objects.filter(
            project=project,
            is_active=True,
            transport="http",
        ).order_by("name", "pk")
        links = dict(
            PortalSession.objects.filter(
                destination__project=project,
                expires_at__gt=timezone.now(),
                issuer__is_active=True,
                issuer__revoked_at=None,
            ).values_list("destination_id", "expires_at")
        )
        options = {}
        for row in eligible_routes(project).filter(endpoint__in=destinations):
            options.setdefault(row.endpoint_id, []).append(
                {
                    "id": row.pk,
                    "event": row.event_pattern,
                    "enabled": row.is_active,
                    "source": row.source.name,
                }
            )
        return Response(
            {
                "plan": tier,
                "domain_access": domain_access(project.account_id, tier),
                "self_service_capabilities": ["history", "replay", "manage_endpoints"],
                "brand": branding(project.account_id, tier),
                "destinations": [
                    {
                        "id": row.pk,
                        "name": row.name,
                        "expires": links.get(row.pk),
                        "routes": options.get(row.pk, []),
                    }
                    for row in destinations
                ],
            },
            headers=CACHE,
        )

    @extend_schema(request=BrandingInput, responses={200: dict})
    @transaction.atomic
    def put(self, request, project_id):
        project = authorize(request, project_id, lock=True)
        tier = plan(project.account_id)
        form = BrandingInput(data=request.data)
        form.is_valid(raise_exception=True)
        data = form.validated_data
        if data["hostname"] and not domain_access(project.account_id, tier):
            raise PermissionDenied("Your current plan does not include this branding option.")
        brand, _ = PortalBrand.objects.get_or_create(workspace_id=project.account_id)
        if brand.hostname != data["hostname"]:
            brand.challenge, brand.verified_until = uuid4(), None
        for field, value in data.items():
            setattr(brand, field, value)
        brand.save()
        return Response(branding(project.account_id, tier), headers=CACHE)

    @extend_schema(request=dict, responses={200: dict, 201: dict})
    def post(self, request, project_id):
        project = authorize(request, project_id)
        if not isinstance(request.data, dict):
            raise ValidationError("Invalid request.")
        if request.data == {"action": "verify"}:
            brand = get_object_or_404(PortalBrand, workspace_id=project.account_id)
            tier = plan(project.account_id)
            if not brand.hostname or not domain_access(project.account_id, tier):
                raise PermissionDenied()
            if not verified(brand.hostname, brand.challenge):
                raise ValidationError({"detail": "TXT proof not found. Check DNS and retry."})
            # The bounded DNS lookup runs outside locks. Recheck live scope,
            # role, session, billing and the exact saved challenge before the
            # positive observation can mutate the current branding.
            with transaction.atomic():
                current_project = authorize(request, project_id, lock=True)
                if current_project.account_id != project.account_id:
                    raise PermissionDenied()
                if not domain_access(current_project.account_id, plan(current_project.account_id)):
                    raise PermissionDenied()
                expires = timezone.now() + VERIFICATION_TTL
                if not PortalBrand.objects.filter(
                    pk=brand.pk,
                    workspace_id=current_project.account_id,
                    hostname=brand.hostname,
                    challenge=brand.challenge,
                ).update(verified_until=expires):
                    raise ValidationError("Domain changed. Refresh the portal.")
            return Response(
                {
                    "verified": True,
                    "verification_expires_at": expires,
                },
                headers=CACHE,
            )
        with transaction.atomic():
            project = authorize(request, project_id, lock=True)
            pk = serializers.UUIDField().run_validation(request.data.get("destination"))
            endpoint = get_object_or_404(
                Endpoint.objects.select_for_update(),
                project=project,
                pk=pk,
                transport="http",
                is_active=True,
            )
            if request.data.get("action") == "revoke":
                PortalSession.objects.filter(destination=endpoint).delete()
                return Response({"revoked": True}, headers=CACHE)
            if request.data.get("action") != "issue":
                raise ValidationError("Choose a portal action.")
            ids = serializers.ListField(
                child=serializers.UUIDField(), max_length=100
            ).run_validation(request.data.get("routes", []))
            selected = list(eligible_routes(project).filter(endpoint=endpoint, pk__in=ids))
            if len(selected) != len(ids) or len({r.event_pattern for r in selected}) != len(ids):
                raise ValidationError({"detail": "Select one connection per event type."})
            from .portal_self_service import validate_capabilities

            capabilities = validate_capabilities(request.data.get("capabilities", []))
            raw = secrets.token_urlsafe(32)
            expires = min(request.auth.expires_at, timezone.now() + timedelta(minutes=15))
            PortalSession.objects.update_or_create(
                destination=endpoint,
                defaults={
                    "digest": digest(raw),
                    "issuer": request.auth,
                    "expires_at": expires,
                    "scope_digest": scope(endpoint, selected),
                    "test_id": uuid4(),
                    "test_receipt": None,
                    "route_ids": [str(pk) for pk in ids],
                    "capabilities": capabilities,
                },
            )
            current = branding(project.account_id, plan(project.account_id))
            return Response(
                {
                    "token": raw,
                    "expires": expires,
                    "hostname": current["hostname"] if current["verified"] else "",
                },
                status=201,
                headers=CACHE,
            )


class GuestThrottle(SimpleRateThrottle):
    scope = "customer-portal"
    rate = "40/min"

    def get_cache_key(self, request, view):
        return "customer-portal:" + digest(request.headers.get("X-Portal-Session", "")[:64])


class PortalCustomer(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [GuestThrottle]

    @extend_schema(request=dict, responses={200: dict})
    @transaction.atomic
    def post(self, request):
        if not isinstance(request.data, dict):
            raise ValidationError("Invalid request.")
        raw = request.headers.get("X-Portal-Session", "")
        if not re.fullmatch(r"[\w-]{43}", raw, re.ASCII):
            raise Http404
        session = get_object_or_404(PortalSession, digest=digest(raw))
        project = session.destination.project
        lock_workspace(project.account_id, require_active=True)
        project = get_object_or_404(
            Project.objects.select_for_update(no_key=True),
            pk=project.pk,
            account_id=project.account_id,
            is_active=True,
            environment="production",
        )
        tier = require_portal(project.account_id)
        issuer = get_object_or_404(
            ControlToken.objects.select_for_update(no_key=True),
            pk=session.issuer_id,
            user__is_active=True,
            name="Dashboard session",
        )
        if (
            issuer.purpose
            or not issuer.is_usable()
            or not (
                deferred_enrollment(issuer.user)
                if issuer.dashboard_without_mfa
                else issuer.mfa_verified_at
                and UserMFA.objects.filter(user=issuer.user, confirmed_at__isnull=False).exists()
            )
        ):
            raise Http404
        membership = get_object_or_404(
            AccountMembership.objects.select_for_update(no_key=True),
            account_id=project.account_id,
            user=issuer.user,
            is_active=True,
            role__in=["owner", "admin"],
        )
        if issuer.login_method == ControlToken.LoginMethod.SAML:
            _validated_saml_scope(
                issuer, account_id=project.account_id, membership_id=membership.pk
            )
        endpoint = get_object_or_404(
            Endpoint.objects.select_for_update(),
            pk=session.destination_id,
            project=project,
            is_active=True,
            transport="http",
        )
        session = get_object_or_404(
            PortalSession.objects.select_for_update(),
            digest=digest(raw),
            destination=endpoint,
            issuer=issuer,
            expires_at__gt=timezone.now(),
        )
        rows = list(
            eligible_routes(project)
            .filter(endpoint=endpoint, pk__in=session.route_ids)
            .select_for_update(of=("self",))
        )
        if session.scope_digest != scope(endpoint, rows):
            raise Http404
        action = request.data.get("action")
        from .portal_self_service import self_service

        if action in (
            "history", "history_detail", "replay", "endpoint_create",
            "endpoint_update", "endpoint_rotate", "endpoint_toggle",
        ):
            return self_service(request, project, endpoint, session, rows, action)
        if action == "toggle":
            row = next((r for r in rows if str(r.pk) == request.data.get("id")), None)
            if not row or type(request.data.get("enabled")) is not bool:
                raise Http404
            source = get_object_or_404(
                IncomingSource.objects.select_for_update(),
                pk=row.source_id,
                project=project,
                is_active=True,
            )
            if row.is_active != request.data["enabled"]:
                if request.data["enabled"]:
                    _validate_runtime(project, source, enabling=True)
                    require_ingress_slot(project, "route")
                else:
                    _guard_last_route(project, source, row)
                row.is_active = request.data["enabled"]
                row.save(update_fields=["is_active"])
                _touch(source)
                session.scope_digest = scope(endpoint, rows)
                session.save(update_fields=["scope_digest"])
        elif action == "test" and not session.test_receipt:
            if not project.django_admission_epoch:
                raise ValidationError({"detail": "Test delivery is unavailable for this receiver."})
            try:
                _, cap = studio._command(project, endpoint)
                status, receipt = studio._command(
                    project,
                    endpoint,
                    generation=cap["generation"],
                    quick=True,
                    draft={
                        "request_id": session.test_id,
                        "event_type": "webhook.test",
                        "payload_json": studio._QUICK_PAYLOAD,
                    },
                )
            except studio.UnconfirmedStudioCommand:
                return Response({"detail": "Test unconfirmed. Retry this same test."}, status=503)
            if status not in (200, 201):
                return Response({"detail": "Test not accepted."}, status=status)
            session.test_receipt = receipt["id"]
            session.save(update_fields=["test_receipt"])
        elif action not in ("read", "test"):
            raise ValidationError("Unknown action.")
        brand = branding(project.account_id, tier)
        from .portal_self_service import portal_endpoint_inventory

        return Response(
            {
                "brand": {key: brand[key] for key in DEFAULT},
                "receiver": urlsplit(endpoint.url).hostname,
                "subscriptions": [
                    {"id": r.pk, "event": r.event_pattern, "enabled": r.is_active} for r in rows
                ],
                "expires": session.expires_at,
                "receipt": session.test_receipt,
                "capabilities": session.capabilities,
                "destination": str(endpoint.pk),
                "endpoints": portal_endpoint_inventory(project, endpoint, session, rows),
            },
            headers=CACHE,
        )
