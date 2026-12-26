"""Control v2 drafts for reviewing and confirming exact one-time payment terms."""

from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.response import Response

from apps.controlplane.base import ControlPlaneAuthenticatedView

from .commercial_offers import (
    PLAN_CODES,
    confirm_quote,
    issue_quote,
    read_quote,
    withdraw_consent,
)


class IssueCommercialQuote(serializers.Serializer):
    def validate(self, data):
        if self.initial_data:
            raise ValidationError("Price and product terms are set only by the approved catalog.")
        return data


class ConfirmCommercialQuote(serializers.Serializer):
    accepted = serializers.BooleanField()
    terms_digest = serializers.RegexField(r"^[0-9a-f]{64}$")
    expected_amount_minor = serializers.IntegerField(min_value=100, max_value=2_147_483_647)
    currency = serializers.RegexField(r"^[A-Z]{3}$")
    consent_version = serializers.RegexField(r"^[a-zA-Z0-9_.:-]{1,64}$")

    def validate(self, data):
        if not data["accepted"] or set(self.initial_data) - self.fields.keys():
            raise ValidationError("Explicit acceptance is required for this one-time offer.")
        return data


class CommercialQuoteReceipt(serializers.Serializer):
    quote_id = serializers.UUIDField()
    plan_code = serializers.CharField()
    offer_revision = serializers.IntegerField()
    terms_digest = serializers.CharField()
    terms = serializers.DictField()
    consent_version = serializers.CharField()
    expires_at = serializers.DateTimeField()
    consented_at = serializers.DateTimeField(allow_null=True)
    revoked_at = serializers.DateTimeField(allow_null=True)
    payment_available = serializers.BooleanField()


def _receipt(quote):
    return Response(
        {
            "quote_id": str(quote.pk),
            "plan_code": quote.offer.plan_code,
            "offer_revision": quote.offer.revision,
            "terms_digest": quote.terms_digest,
            "terms": quote.offer.offer_terms,
            "consent_version": quote.offer.consent_version,
            "expires_at": quote.expires_at,
            "consented_at": quote.consented_at,
            "revoked_at": quote.revoked_at,
            # Until the provider's price/time, authorized receipt and settlement
            # contracts are accepted, no owner route issues a payment link.
            "payment_available": False,
        },
    )


class CommercialOfferView(ControlPlaneAuthenticatedView):
    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "private, no-store"
        return response


class IssueCommercialQuoteView(CommercialOfferView):
    @extend_schema(request=IssueCommercialQuote, responses={200: CommercialQuoteReceipt})
    def post(self, request, project_id, plan_code):
        if plan_code not in PLAN_CODES:
            raise NotFound()
        serializer = IssueCommercialQuote(data=request.data)
        serializer.is_valid(raise_exception=True)
        return _receipt(issue_quote(request.user, project_id, plan_code, auth=request.auth))


class CommercialQuoteDetailView(CommercialOfferView):
    @extend_schema(responses={200: CommercialQuoteReceipt})
    def get(self, request, project_id, quote_id):
        return _receipt(read_quote(request.user, project_id, quote_id, auth=request.auth))


class CommercialQuoteConsentView(CommercialOfferView):
    @extend_schema(request=ConfirmCommercialQuote, responses={200: CommercialQuoteReceipt})
    def post(self, request, project_id, quote_id):
        serializer = ConfirmCommercialQuote(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        return _receipt(
            confirm_quote(
                request.user,
                project_id,
                quote_id,
                auth=request.auth,
                digest=data["terms_digest"],
                amount=data["expected_amount_minor"],
                currency=data["currency"],
                consent_version=data["consent_version"],
            ),
        )

    @extend_schema(responses={200: CommercialQuoteReceipt})
    def delete(self, request, project_id, quote_id):
        return _receipt(withdraw_consent(request.user, project_id, quote_id, auth=request.auth))
