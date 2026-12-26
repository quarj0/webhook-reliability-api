"""Owner-only custom hostname configuration; never call provider from web requests."""

from django.db import transaction
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response

from apps.controlplane.models import AccountMembership

from .domain_authority import domain_authority
from .domain_edge import edge_key
from .domain_lifecycle import STATE, configured_target, domain_ready, mark_deleting, request_claim
from .domain_models import PortalDomain
from .domain_provider import public_subdomain
from .views import MerchantView, Strict, audit, merchant


class PortalDomainInput(Strict):
    hostname = serializers.CharField(max_length=253)

    def validate_hostname(self, value):
        try:
            return public_subdomain(value)
        except ValueError:
            raise serializers.ValidationError(
                "Use an eligible customer-owned public subdomain."
            ) from None


def _owner(project, token):
    if not AccountMembership.objects.filter(
        account_id=project.account_id,
        user_id=token.user_id,
        is_active=True,
        role=AccountMembership.Role.OWNER,
    ).exists():
        raise PermissionDenied("Only the workspace owner can manage a custom hostname.")


def domain_data(project, row):
    entitlement = domain_authority(project.account_id)
    target = configured_target()
    return {
        "custom_domain_available": entitlement is not None,
        "commissioning_configured": bool(target and edge_key()),
        "domain": None
        if row is None
        else {
            "id": str(row.pk),
            "hostname": row.hostname,
            "state": row.state,
            "ready": domain_ready(row),
            "status": row.last_result,
            "dns_records": [
                {"type": "CNAME", "name": row.hostname, "value": row.cname_target},
                {
                    "type": "TXT",
                    "name": "_hookstride-portal." + row.hostname,
                    "value": row.dns_challenge,
                },
            ]
            if row.state in (STATE.PROOF_REQUIRED, STATE.PROVISIONING, STATE.ACTIVE)
            else [],
            "pending_until": row.pending_until,
        },
    }


class DomainView(MerchantView):
    @extend_schema(responses=dict)
    @transaction.atomic
    def get(self, request, project_id):
        project, _ = merchant(request, project_id)
        row = PortalDomain.objects.filter(workspace_id=project.account_id).first()
        return Response(domain_data(project, row))

    @extend_schema(
        request=PortalDomainInput, responses={200: dict, 201: dict, 409: dict, 503: dict}
    )
    @transaction.atomic
    def post(self, request, project_id):
        project, token = merchant(request, project_id)
        _owner(project, token)
        authority = domain_authority(project.account_id)
        if authority is None:
            raise PermissionDenied(
                {
                    "detail": "Team, approved Custom or active Flex domain hosting is required.",
                    "code": "PLAN_FEATURE_REQUIRED",
                    "feature": "custom_portal_domain",
                }
            )
        data = PortalDomainInput(data=request.data)
        data.is_valid(raise_exception=True)
        hostname = data.validated_data["hostname"]
        row = (
            PortalDomain.objects.select_for_update()
            .filter(
                workspace_id=project.account_id,
            )
            .first()
        )
        if row:
            if row.hostname == hostname:
                return Response(domain_data(project, row))
            return Response({"detail": "Remove the current custom domain first."}, status=409)
        target = configured_target()
        if not target or not edge_key():
            return Response({"detail": "Custom hostname service is not commissioned."}, status=503)
        if PortalDomain.objects.filter(hostname=hostname, create_intent_at__isnull=False).exists():
            return Response({"detail": "Hostname is unavailable."}, status=409)
        row = request_claim(project.account_id, hostname, authority, target)
        audit(project, token, "domain.requested", row.pk)
        return Response(domain_data(project, row), status=201)

    @extend_schema(request=None, responses={204: None})
    @transaction.atomic
    def delete(self, request, project_id):
        project, token = merchant(request, project_id)
        _owner(project, token)
        row = (
            PortalDomain.objects.select_for_update()
            .filter(
                workspace_id=project.account_id,
            )
            .first()
        )
        if row and row.state != STATE.DELETING:
            mark_deleting(row)
            audit(project, token, "domain.removal_requested", row.pk)
        return Response(status=204)


class DomainVerifyView(MerchantView):
    @extend_schema(request=None, responses={202: dict, 404: dict})
    @transaction.atomic
    def post(self, request, project_id):
        project, token = merchant(request, project_id)
        _owner(project, token)
        row = (
            PortalDomain.objects.select_for_update()
            .filter(
                workspace_id=project.account_id,
            )
            .first()
        )
        if row is None or row.state == STATE.DELETING:
            return Response({"detail": "No custom hostname awaiting verification."}, status=404)
        # A UI "check DNS" action expedites the bounded worker; it cannot call
        # DNS/Cloudflare or assert that a hostname is verified.
        row.next_check_at = timezone.now()
        row.save(update_fields=["next_check_at"])
        return Response(domain_data(project, row), status=202)
