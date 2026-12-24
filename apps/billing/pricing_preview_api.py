"""Scoped, signed, non-payable preview of the prospective pricing catalog."""

import hashlib
import json

from django.core import signing
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.response import Response

from apps.billing.capacity_quote_api import (
    QUOTE_TTL,
    CapacityView,
    VerifyCapacityQuote,
    _reject_unknown,
    _scope,
)
from apps.billing.continuity_pricing import candidate_catalog, planning_quote
from apps.billing.plan_policy import POLICY_VERSION

PRICING_SCHEMA_VERSION = 1
PRICING_SALT = "hookstride-pricing-preview-v1"
PRICING_PLANS = ("free", "flex", "team", "custom")


class StrictPricingInteger(serializers.IntegerField):
    def to_internal_value(self, data):
        # Do not let booleans, decimal numbers or numeric strings become quantities.
        if type(data) is not int:
            raise ValidationError("Expected a whole-number JSON integer.")
        return super().to_internal_value(data)


class PricingSelection(serializers.Serializer):
    plan = serializers.ChoiceField(choices=PRICING_PLANS)
    event_units = StrictPricingInteger(min_value=0, max_value=2_147_483_647)
    workspace_projects = StrictPricingInteger(
        min_value=1, max_value=2_147_483_647, required=False
    )
    retention_days = StrictPricingInteger(
        min_value=1, max_value=2_147_483_647, required=False
    )
    delivery_capacity_per_second = StrictPricingInteger(
        min_value=1, max_value=2_147_483_647, required=False
    )

    def validate(self, data):
        _reject_unknown(self)
        if data["plan"] != "custom" and set(data) - {"plan", "event_units"}:
            raise ValidationError("Configuration add-ons require Custom.")
        return data


class PricingLine(serializers.Serializer):
    code = serializers.CharField()
    amount_cents = serializers.IntegerField(min_value=0)


class VerifiedPricingReceipt(serializers.Serializer):
    schema_version = serializers.IntegerField()
    product_policy_version = serializers.IntegerField()
    catalog_revision = serializers.CharField(min_length=64, max_length=64)
    catalog_version = serializers.CharField()
    credit_unit_policy_id = serializers.CharField()
    plan = serializers.ChoiceField(choices=PRICING_PLANS)
    currency = serializers.ChoiceField(choices=("USD",))
    billing_period = serializers.ChoiceField(choices=("monthly", "prepaid_pack"))
    event_units = serializers.IntegerField(min_value=0)
    capacity_units = serializers.IntegerField(min_value=0)
    workspace_projects = serializers.IntegerField(min_value=1)
    retention_days = serializers.IntegerField(min_value=1)
    delivery_capacity_per_second = serializers.IntegerField(min_value=1, allow_null=True)
    line_items = PricingLine(many=True)
    amount_cents = serializers.IntegerField(min_value=0)
    payment_available = serializers.BooleanField()
    commercial_review_required = serializers.BooleanField()
    expires_at_epoch_seconds = serializers.IntegerField()


class SignedPricingReceipt(VerifiedPricingReceipt):
    quote = serializers.CharField(max_length=6144)


class PricingCommercialReview(serializers.Serializer):
    code = serializers.ChoiceField(choices=("COMMERCIAL_REVIEW_REQUIRED",))
    payment_available = serializers.BooleanField()
    commercial_review_required = serializers.BooleanField()


def pricing_catalog_revision():
    data = {
        "schema_version": PRICING_SCHEMA_VERSION,
        "product_policy_version": POLICY_VERSION,
        "catalog": candidate_catalog(),
    }
    return hashlib.sha256(
        json.dumps(data, separators=(",", ":"), sort_keys=True).encode(),
    ).hexdigest()


def _pricing_response(selection):
    return {
        "schema_version": PRICING_SCHEMA_VERSION,
        "product_policy_version": POLICY_VERSION,
        "catalog_revision": pricing_catalog_revision(),
        **planning_quote(**selection),
    }


def _commercial_review_response():
    return Response(
        {
            "code": "COMMERCIAL_REVIEW_REQUIRED",
            "payment_available": False,
            "commercial_review_required": True,
        },
        status=422,
    )


class PricingPreviewView(CapacityView):
    @extend_schema(
        request=PricingSelection,
        responses={200: SignedPricingReceipt, 422: PricingCommercialReview},
    )
    def post(self, request, project_id):
        project = self.project(request, project_id)
        serializer = PricingSelection(data=request.data)
        serializer.is_valid(raise_exception=True)
        selection = serializer.validated_data
        try:
            response = _pricing_response(selection)
        except ValueError:
            # Beyond the quoted envelope: no amount, authorization or charge.
            return _commercial_review_response()
        expires = int((timezone.now() + QUOTE_TTL).timestamp())
        response["quote"] = signing.dumps(
            {
                "scope": _scope(project, request.user),
                "version": PRICING_SCHEMA_VERSION,
                "revision": response["catalog_revision"],
                "selection": selection,
                "expires": expires,
            },
            salt=PRICING_SALT,
        )
        response["expires_at_epoch_seconds"] = expires
        return Response(response)


class PricingPreviewVerificationView(CapacityView):
    @extend_schema(
        request=VerifyCapacityQuote,
        responses={200: VerifiedPricingReceipt, 404: dict, 409: dict, 410: dict},
    )
    def post(self, request, project_id):
        project = self.project(request, project_id)
        serializer = VerifyCapacityQuote(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            quote = signing.loads(serializer.validated_data["quote"], salt=PRICING_SALT)
        except (signing.BadSignature, ValueError, TypeError):
            raise NotFound() from None
        if not isinstance(quote, dict) or quote.get("scope") != _scope(project, request.user):
            raise NotFound()
        if quote.get("version") != PRICING_SCHEMA_VERSION:
            return Response({"code": "QUOTE_VERSION_RETIRED"}, status=409)
        if type(quote.get("expires")) is not int or quote["expires"] <= timezone.now().timestamp():
            return Response({"code": "QUOTE_EXPIRED"}, status=410)
        if quote.get("revision") != pricing_catalog_revision():
            return Response({"code": "QUOTE_POLICY_CHANGED"}, status=409)

        # Even a valid historic token is replayable only as a preview.
        serializer = PricingSelection(data=quote.get("selection"))
        if not serializer.is_valid():
            return Response({"code": "QUOTE_VERSION_RETIRED"}, status=409)
        try:
            current = _pricing_response(serializer.validated_data)
        except ValueError:
            return Response({"code": "QUOTE_POLICY_CHANGED"}, status=409)
        if quote.get("revision") != current["catalog_revision"]:
            return Response({"code": "QUOTE_POLICY_CHANGED"}, status=409)
        return Response({**current, "expires_at_epoch_seconds": quote["expires"]})
