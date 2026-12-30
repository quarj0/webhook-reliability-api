"""A test-mode-only quote and checkout API, separate from legacy purchases."""

import secrets
from datetime import timedelta
from urllib.parse import urlsplit

from django.conf import settings
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.response import Response

from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.controlplane.models import BillingRecord, ProjectSubscription

from . import custom_offers
from .continuity_pricing import TEAM_INCLUDED_UNITS
from .control_api import _owner
from .models import UsdCheckoutQuote
from .purchase_terms import snapshot_plan
from .renewal import (
    _workspace_team_renewals,
    checkout_integration_identity,
    note_unissued_checkout,
    renewal_available,
    reserve_checkout,
)
from .usd_fx import FX_ATTRIBUTION_URL, FX_NAME, observed_rate
from .usd_pricing import FLEX_UNIT, MAX_USD_BUNDLES, UsdOffer, quote_offer, usd_offers
from .views import _paystack, _plan_catalog, usd_checkout_scope
from .workspace_entitlements import lock_workspace

QUOTE_VALIDITY = timedelta(minutes=10)


class QuoteSerializer(serializers.Serializer):
    plan_code = serializers.ChoiceField(choices=("flex", "team", "custom"))
    offer_id = serializers.UUIDField(required=False)
    configuration = serializers.DictField(required=False)
    flex_bundles = serializers.IntegerField(
        min_value=1, max_value=MAX_USD_BUNDLES, default=1,
    )


class ConfirmSerializer(serializers.Serializer):
    renew_team = serializers.BooleanField(default=False)
    quote_id = serializers.UUIDField()


def _guard():
    if not usd_checkout_scope():
        raise NotFound()


def _catalog():
    plans = _plan_catalog()
    # Newly quoted terms are independent of the historical GHS catalog.
    plans["flex"]["credits_per_purchase"] = FLEX_UNIT
    plans["team"]["monthly_event_quota"] = TEAM_INCLUDED_UNITS
    return plans, usd_offers(plans["flex"], plans["team"])


def _terms(plans, offer, amount_minor):
    return snapshot_plan({
        **plans["team" if offer.plan_code == "custom" else offer.plan_code],
        "monthly_event_quota": offer.monthly_event_quota,
        "amount_minor": amount_minor,
        "currency": "GHS",
        **({"credits_per_purchase": offer.credits_per_purchase}
           if offer.plan_code == "flex" else {}),
    })


def _shape(offer):
    return {
        "plan_code": offer.plan_code,
        "flex_bundles": offer.bundles,
        "list_amount_minor": offer.list_amount_minor,
        "list_currency": "USD",
        "credits_per_purchase": offer.credits_per_purchase,
        "monthly_event_quota": offer.monthly_event_quota,
    }


def _changed():
    return Response(
        {"detail": "Checkout quote changed or expired. Request a new quote before buying."},
        status=409,
    )


def _pending():
    return Response(
        {"detail": "Checkout not confirmed. Check billing history before trying another quote."},
        status=503,
    )


class SandboxBillingView(ControlPlaneAuthenticatedView):
    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "private, no-store"
        return response


class UsdQuoteView(SandboxBillingView):
    @extend_schema(responses={200: dict})
    def get(self, request, project_id):
        _guard()
        project = _owner(request.user, project_id)
        _, offers = _catalog()
        return Response({
            "custom_offers": [
                custom_offers.terms(row) for row in custom_offers.available(project)
                .exclude(reference__startswith="catalog:").order_by("-created_at")[:10]
            ],
            "offers": [_shape(offer) for offer in offers],
            "settlement_currency": "GHS",
            "rates_attribution_url": FX_ATTRIBUTION_URL,
            "auto_renew": False,
        })

    @extend_schema(request=QuoteSerializer, responses={201: dict, 503: dict})
    def post(self, request, project_id):
        _guard()
        project = _owner(request.user, project_id)
        serializer = QuoteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        plans, offers = _catalog()
        offer = next((
            item for item in offers
            if (item.plan_code, item.bundles) == (data["plan_code"], data["flex_bundles"])
        ), None)
        custom = None
        if data["plan_code"] == "custom":
            if ("configuration" in data) == ("offer_id" in data):
                raise ValidationError("Specify a configuration or an approved offer.")
            if "configuration" in data:
                custom = custom_offers.configured_offer(project, data["configuration"])
            else:
                custom = get_object_or_404(custom_offers.available(project), pk=data["offer_id"])
            if data["flex_bundles"] != 1 or not custom_offers.can_start(project):
                return _changed()
            offer = UsdOffer("custom", 1, custom.usd_cents, 0, custom.event_units)
        if offer is None:
            raise ValidationError({"detail": "Unsupported plan or quantity."})
        try:
            observation = observed_rate()
            now = timezone.now()
            settlement = quote_offer(offer, observation, now=now)
        except ValueError:
            return Response({"detail": "A fresh exchange rate is unavailable."}, status=503)
        # An available observation near the freshness limit does not extend that limit.
        expiry = min(now + QUOTE_VALIDITY, observation.observed_at + timedelta(hours=36))
        if expiry <= now or settlement.amount_minor < 100:
            return Response({"detail": "A fresh exchange rate is unavailable."}, status=503)
        if custom:
            expiry = min(expiry, custom.expires_at)
            if expiry <= now:
                return _changed()
        with transaction.atomic():
            if custom and "configuration" in data:
                custom.save(force_insert=True)
            quote = UsdCheckoutQuote.objects.create(
                project=project, owner=request.user, plan_code=offer.plan_code,
                custom_terms=custom_offers.terms(custom) if custom else None,
                bundles=offer.bundles, expires_at=expiry,
                list_amount_minor=settlement.list_amount_minor,
                plan=_terms(plans, offer, settlement.amount_minor),
                fx_source=FX_NAME, fx_ghs_per_usd=observation.ghs_per_usd,
                fx_observed_at=observation.observed_at,
            )
        return Response({
            **_shape(offer), "custom_terms": quote.custom_terms,
            "quote_id": str(quote.pk),
            "team_renewal_available": offer.plan_code == "team" and renewal_available(),
            "amount_minor": settlement.amount_minor,
            "currency": settlement.currency,
            "expires_at": expiry,
            "rates_attribution_url": FX_ATTRIBUTION_URL,
        }, status=201)


class UsdCheckoutView(SandboxBillingView):
    @extend_schema(request=ConfirmSerializer, responses={200: dict, 201: dict, 409: dict})
    def post(self, request, project_id):
        _guard()
        project = _owner(request.user, project_id)
        serializer = ConfirmSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        quote_id = serializer.validated_data["quote_id"]
        renew = serializer.validated_data["renew_team"]
        if renew and request.data.get("renew_team") is not True:
            raise ValidationError("Explicit renewal consent is required.")
        identity = checkout_integration_identity()
        with transaction.atomic():
            lock_workspace(project.account_id)
            project = _owner(request.user, project_id)
            quote = get_object_or_404(
                UsdCheckoutQuote.objects.select_for_update(), pk=quote_id,
                project=project, owner=request.user,
            )
            if quote.plan_code != "custom" and custom_offers.CustomOffer.objects.filter(
                project__account_id=project.account_id, contract__status="approved",
                contract__valid_until__gt=timezone.now(),
            ).exists():
                return _changed()
            if renew and (quote.plan_code != "team" or not renewal_available()):
                raise ValidationError("Team renewal is unavailable.")
            if quote.record_id:
                if quote.integration_identity != identity:
                    return _pending()
                record = BillingRecord.objects.get(pk=quote.record_id)
                if (
                    record.status not in (BillingRecord.Status.UNVERIFIED,
                                          BillingRecord.Status.PENDING)
                    or record.provider_status in ("success", "failed", "abandoned")
                    or record.checkout_absent_at is not None
                ):
                    return _changed()
                pending = (record.subscription.metadata or {}).get("renewal_reference")
                if renew != (pending == record.external_id):
                    return _changed()
                if quote.authorization_url:
                    return Response({
                        "reference": record.external_id,
                        "authorization_url": quote.authorization_url,
                    })
                return _pending()
            now = timezone.now()
            if quote.expires_at <= now:
                return _changed()
            plans, offers = _catalog()
            offer = next((
                item for item in offers
                if (item.plan_code, item.bundles) == (quote.plan_code, quote.bundles)
            ), None)
            custom = None
            if quote.plan_code == "custom":
                custom = custom_offers.available(project).select_for_update(of=("self",)).filter(
                    pk=quote.custom_terms["id"],
                ).first()
                if (not custom or quote.custom_terms != custom_offers.terms(custom)
                        or not custom_offers.can_start(project)):
                    return _changed()
                offer = UsdOffer("custom", 1, custom.usd_cents, 0, custom.event_units)
            if (
                offer is None or offer.list_amount_minor != quote.list_amount_minor
                or _terms(plans, offer, quote.plan["amount_minor"]) != quote.plan
            ):
                return _changed()
            subscription = ProjectSubscription.objects.select_for_update().get(project=project)
            if subscription.provider not in (
                ProjectSubscription.Provider.DIRECT, ProjectSubscription.Provider.MANUAL,
            ):
                raise PermissionDenied("Switch billing providers before checkout.")
            if subscription.plan_code != quote.plan_code and (
                (subscription.plan_code == "flex"
                 and int((subscription.metadata or {}).get("flex_credits", 0)) > 0)
                or (subscription.status == ProjectSubscription.Status.ACTIVE
                    and subscription.current_period_end
                    and subscription.current_period_end > now)
            ):
                raise PermissionDenied("Use the existing prepaid plan before switching plans.")
            if quote.plan_code == "team" and _workspace_team_renewals(project.account_id).exists():
                return _changed()
            record = reserve_checkout(
                project, request.user, reference="whr_" + secrets.token_hex(16),
                plan_code="team" if custom else quote.plan_code, plan=quote.plan, auto_renew=renew,
                usd_consent=(quote.list_amount_minor, identity) if renew else None,
            )
            if custom:
                custom.reserved_quote = quote
                custom.save(update_fields=["reserved_quote"])
            quote.record = record
            quote.integration_identity = identity
            quote.save(update_fields=["record", "integration_identity"])
        try:
            reply = _paystack("/transaction/initialize", payload={
                "email": request.user.email,
                **({"channels": ["card"]} if renew else {}),
                "amount": str(record.amount_minor),
                "currency": record.currency,
                "reference": record.external_id,
                "callback_url": (
                    f"{settings.HOOKSTRIDE_FRONTEND_ORIGIN}/dashboard/projects/{project.pk}/billing"
                ),
            })
            url = reply["authorization_url"]
            if not isinstance(url, str) or len(url) > 2048:
                raise ValueError("Invalid Paystack checkout URL.")
            parsed = urlsplit(url)
            if (
                parsed.scheme != "https" or not parsed.hostname
                or not (parsed.hostname == "paystack.com"
                        or parsed.hostname.endswith(".paystack.com"))
                or parsed.username or parsed.password or parsed.port not in (443, None)
            ):
                raise ValueError("Invalid Paystack checkout URL.")
        except (KeyError, ValueError, TypeError):
            note_unissued_checkout(record.external_id, identity)
            return _pending()
        UsdCheckoutQuote.objects.filter(pk=quote.pk).update(authorization_url=url)
        return Response({
            "authorization_url": url, "reference": record.external_id,
        }, status=201)
