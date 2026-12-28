"""Project-owner APIs for capacity planning and current contract entitlements."""

from datetime import timedelta

from django.core import signing
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.response import Response

from apps.billing.capacity_quote import (
    PLAN_ORDER,
    RESOURCE_KEYS,
    SCHEMA_VERSION,
    UNLIMITED_CAPACITY_KEYS,
    capacity_catalog,
    capacity_selection,
    catalog_revision,
    proposed_security_features,
)
from apps.billing.control_api import _owner
from apps.billing.enterprise_contracts import active_enterprise_contract
from apps.billing.paid_security import paid_security_entitlement
from apps.billing.plan_policy import ENTERPRISE_CONTRACT_FEATURES, POLICY_VERSION
from apps.billing.workspace_entitlements import workspace_project_allowance
from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.webhooks.models import Project

SALT = "hookstride-capacity-planning-v1"
QUOTE_TTL = timedelta(minutes=15)


def _reject_unknown(serializer):
    if set(serializer.initial_data) - serializer.fields.keys():
        raise ValidationError("Unknown capacity planning fields.")


class CapacityRequirements(serializers.Serializer):
    resources = serializers.DictField(
        child=serializers.IntegerField(min_value=1, max_value=2_147_483_647),
        required=False,
        default=dict,
    )
    enterprise_features = serializers.ListField(
        child=serializers.ChoiceField(choices=sorted(ENTERPRISE_CONTRACT_FEATURES)),
        max_length=len(ENTERPRISE_CONTRACT_FEATURES),
        required=False,
        default=list,
    )

    def validate(self, data):
        _reject_unknown(self)
        resources = data["resources"]
        features = data["enterprise_features"]
        if set(resources) - set(RESOURCE_KEYS):
            raise ValidationError("Unsupported resource requirement.")
        if not resources and not features:
            raise ValidationError("Supply at least one resource or Enterprise feature.")
        if len(features) != len(set(features)):
            raise ValidationError("Duplicate Enterprise feature.")
        return {"resources": resources, "enterprise_features": sorted(features)}


class VerifyCapacityQuote(serializers.Serializer):
    quote = serializers.CharField(max_length=6144, trim_whitespace=False)

    def validate(self, data):
        _reject_unknown(self)
        return data


class CapacityMismatch(serializers.Serializer):
    resource = serializers.ChoiceField(choices=RESOURCE_KEYS)
    required = serializers.IntegerField(min_value=1)
    policy_limit = serializers.IntegerField(min_value=0, allow_null=True)
    reason = serializers.ChoiceField(choices=("unverified_policy", "above_policy"))


class CapacityPlanOption(serializers.Serializer):
    plan_code = serializers.ChoiceField(choices=PLAN_ORDER)
    resource_fit = serializers.BooleanField()
    unmet = CapacityMismatch(many=True)
    feature_fit = serializers.BooleanField()
    unmet_features = serializers.ListField(
        child=serializers.ChoiceField(choices=sorted(ENTERPRISE_CONTRACT_FEATURES)),
    )


class VerifiedCapacityQuoteReceipt(serializers.Serializer):
    schema_version = serializers.IntegerField()
    product_policy_version = serializers.IntegerField()
    catalog_revision = serializers.CharField(min_length=64, max_length=64)
    requirements = CapacityRequirements()
    options = CapacityPlanOption(many=True)
    unlimited_resources = serializers.ListField(child=serializers.ChoiceField(
        choices=sorted(UNLIMITED_CAPACITY_KEYS),
    ))
    lowest_standard_resource_fit = serializers.ChoiceField(choices=PLAN_ORDER, allow_null=True)
    standard_fit = serializers.ChoiceField(choices=PLAN_ORDER, allow_null=True)
    commercial_review_required = serializers.BooleanField()
    payment_available = serializers.BooleanField()
    expires_at_epoch_seconds = serializers.IntegerField()


class SignedCapacityQuoteReceipt(VerifiedCapacityQuoteReceipt):
    quote = serializers.CharField(max_length=6144)


class WorkspaceProjectEntitlement(serializers.Serializer):
    active = serializers.IntegerField()
    limit = serializers.IntegerField(allow_null=True)


class EnterpriseEntitlement(serializers.Serializer):
    approved = serializers.BooleanField()
    valid_until = serializers.DateTimeField(allow_null=True)
    features = serializers.ListField(
        child=serializers.ChoiceField(choices=sorted(ENTERPRISE_CONTRACT_FEATURES)),
    )
    custom_resource_limits = serializers.DictField(allow_null=True)


class SecurityEntitlement(serializers.Serializer):
    included = serializers.BooleanField()
    standard_plan = serializers.ChoiceField(choices=("flex", "team"), allow_null=True)
    standard_valid_until = serializers.DateTimeField(allow_null=True)
    custom_contract = serializers.BooleanField()


class CommercialEntitlementsReceipt(serializers.Serializer):
    schema_version = serializers.IntegerField()
    product_policy_version = serializers.IntegerField()
    resource_plan = serializers.ChoiceField(choices=PLAN_ORDER)
    workspace_projects = WorkspaceProjectEntitlement()
    unlimited_resources = serializers.ListField(child=serializers.ChoiceField(
        choices=sorted(UNLIMITED_CAPACITY_KEYS),
    ))
    enterprise_contract = EnterpriseEntitlement()
    security_entitlements = serializers.DictField(child=SecurityEntitlement())
    proposed_security_features = serializers.ListField(
        child=serializers.ChoiceField(choices=sorted(ENTERPRISE_CONTRACT_FEATURES)),
    )
    payment_available = serializers.BooleanField()


class CapacityView(ControlPlaneAuthenticatedView):
    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "private, no-store"
        return response

    def project(self, request, project_id):
        project = _owner(request.user, project_id)
        if project.environment != Project.Environment.PRODUCTION:
            raise NotFound()
        return project


def _scope(project, actor):
    return {
        "workspace": str(project.account_id),
        "project": str(project.pk),
        "owner": str(actor.pk),
    }


def _quote_response(requirements, catalog):
    return {
        "schema_version": SCHEMA_VERSION,
        "product_policy_version": POLICY_VERSION,
        "catalog_revision": catalog_revision(catalog),
        "requirements": requirements,
        **capacity_selection(catalog, **requirements),
    }


class CapacityQuoteView(CapacityView):
    @extend_schema(request=CapacityRequirements, responses={200: SignedCapacityQuoteReceipt})
    def post(self, request, project_id):
        project = self.project(request, project_id)
        serializer = CapacityRequirements(data=request.data)
        serializer.is_valid(raise_exception=True)
        requirements = serializer.validated_data
        response = _quote_response(requirements, capacity_catalog())
        expiry_at = int((timezone.now() + QUOTE_TTL).timestamp())
        response["quote"] = signing.dumps(
            {
                "scope": _scope(project, request.user),
                "version": SCHEMA_VERSION,
                "revision": response["catalog_revision"],
                "requirements": requirements,
                "expires": expiry_at,
            },
            salt=SALT,
        )
        response["expires_at_epoch_seconds"] = expiry_at
        return Response(response)


class CapacityQuoteVerificationView(CapacityView):
    @extend_schema(
        request=VerifyCapacityQuote,
        responses={200: VerifiedCapacityQuoteReceipt, 404: dict, 409: dict, 410: dict},
    )
    def post(self, request, project_id):
        project = self.project(request, project_id)
        serializer = VerifyCapacityQuote(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            quote = signing.loads(serializer.validated_data["quote"], salt=SALT)
        except signing.BadSignature, ValueError, TypeError:
            raise NotFound() from None
        if not isinstance(quote, dict) or quote.get("scope") != _scope(project, request.user):
            raise NotFound()
        if quote.get("version") != SCHEMA_VERSION:
            return Response({"code": "QUOTE_VERSION_RETIRED"}, status=409)
        if type(quote.get("expires")) is not int or quote["expires"] <= timezone.now().timestamp():
            return Response({"code": "QUOTE_EXPIRED"}, status=410)
        current = _quote_response(quote["requirements"], capacity_catalog())
        if quote.get("revision") != current["catalog_revision"]:
            return Response({"code": "QUOTE_POLICY_CHANGED"}, status=409)
        return Response({**current, "expires_at_epoch_seconds": quote["expires"]})


class CommercialEntitlementsView(CapacityView):
    @extend_schema(responses={200: CommercialEntitlementsReceipt})
    def get(self, request, project_id):
        project = self.project(request, project_id)
        now = timezone.now()
        agreement = active_enterprise_contract(project.account_id, now=now)
        allowance = workspace_project_allowance(project.account_id)
        security = {}
        for feature in sorted(ENTERPRISE_CONTRACT_FEATURES):
            subscription = paid_security_entitlement(project.account_id, feature, now=now)
            security[feature] = {
                "included": subscription is not None or agreement is not None,
                "standard_plan": subscription.plan_code if subscription else None,
                "standard_valid_until": subscription.current_period_end if subscription else None,
                "custom_contract": agreement is not None,
            }
        return Response(
            {
                "schema_version": SCHEMA_VERSION,
                "product_policy_version": POLICY_VERSION,
                "resource_plan": allowance.plan,
                "proposed_security_features": proposed_security_features(allowance.plan),
                "security_entitlements": security,
                "workspace_projects": {"active": allowance.active, "limit": allowance.limit},
                "unlimited_resources": sorted(UNLIMITED_CAPACITY_KEYS),
                "enterprise_contract": {
                    "approved": agreement is not None,
                    "valid_until": agreement.valid_until if agreement else None,
                    "features": sorted(ENTERPRISE_CONTRACT_FEATURES) if agreement else [],
                    "custom_resource_limits": None,
                },
                "payment_available": False,
            },
        )
