"""Scoped USD checkout with explicit separation of live and sandbox quotes."""

import os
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
from config.billing_catalog import preserves_staging_legacy_settlement

from .continuity_pricing import FLEX_PACKAGES, TEAM_BASE_CENTS, TEAM_INCLUDED_UNITS
from .control_api import _owner
from .models import UsdCheckoutQuote
from .purchase_terms import snapshot_plan
from .renewal import (
    checkout_integration_identity,
    note_unissued_checkout,
    reserve_checkout,
)
from .usd_fx import FX_ATTRIBUTION_URL, FX_NAME, observed_rate
from .usd_pricing import UsdOffer, preview_settlement
from .views import PRODUCTION_CHECKOUT_ORIGIN, _paystack, _plan_catalog, production_quote_scope
from .workspace_entitlements import lock_workspace

QUOTE_VALIDITY = timedelta(minutes=10)


class QuoteSerializer(serializers.Serializer):
    plan_code = serializers.ChoiceField(choices=("flex", "team"))
    flex_bundles = serializers.IntegerField(
        min_value=1, max_value=FLEX_PACKAGES[-1][0] // FLEX_PACKAGES[0][0], default=1,
    )


class ConfirmSerializer(serializers.Serializer):
    quote_id = serializers.UUIDField()
    payment_mode = serializers.ChoiceField(choices=("test", "live"), default="test")


def _guard(request):
    if production_quote_scope():
        key = settings.PAYSTACK_SECRET_KEY
        if (
            request.get_host() != "api.hookstride.com" or not request.is_secure()
            or not key.startswith("sk_live_") or not key[8:].strip()
        ):
            raise PermissionDenied("Live checkout is unavailable.")
        return "live"
    if not preserves_staging_legacy_settlement(
        allowed_hosts=settings.ALLOWED_HOSTS,
        frontend_origin=settings.HOOKSTRIDE_FRONTEND_ORIGIN,
        paystack_key=settings.PAYSTACK_SECRET_KEY,
        override=bool(os.getenv("BILLING_PLANS_JSON", "").strip()),
    ):
        raise NotFound()
    return "test"


def _catalog():
    plans = _plan_catalog()
    if production_quote_scope():
        # Only the quoted settlement may supply the price. Historical GHS
        # references continue to resolve through the original plan catalog.
        plans["flex"]["credits_per_purchase"] = FLEX_PACKAGES[0][0]
        plans["team"]["monthly_event_quota"] = TEAM_INCLUDED_UNITS
    flex, team = plans["flex"], plans["team"]
    unit = FLEX_PACKAGES[0][0]
    if (
        flex["billing_kind"] != "credits" or flex["credits_per_purchase"] != unit
        or team["billing_kind"] != "period" or team["monthly_event_quota"] != TEAM_INCLUDED_UNITS
    ):
        raise NotFound()
    return plans, (
        *(UsdOffer("flex", units // unit, cents, units, None) for units, cents in FLEX_PACKAGES),
        UsdOffer("team", 1, TEAM_BASE_CENTS, 0, TEAM_INCLUDED_UNITS),
    )


def _terms(plans, offer, amount_minor):
    return snapshot_plan({
        **plans[offer.plan_code],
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
        mode = _guard(request)
        _owner(request.user, project_id)
        _, offers = _catalog()
        return Response({
            "payment_mode": mode,
            "offers": [_shape(offer) for offer in offers],
            "settlement_currency": "GHS",
            "rates_attribution_url": FX_ATTRIBUTION_URL,
            "auto_renew": False,
        })

    @extend_schema(request=QuoteSerializer, responses={201: dict, 503: dict})
    def post(self, request, project_id):
        mode = _guard(request)
        project = _owner(request.user, project_id)
        serializer = QuoteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        plans, offers = _catalog()
        offer = next((
            item for item in offers
            if (item.plan_code, item.bundles) == (data["plan_code"], data["flex_bundles"])
        ), None)
        if offer is None:
            raise ValidationError({"detail": "Unsupported plan or quantity."})
        try:
            observation = observed_rate()
            now = timezone.now()
            settlement = preview_settlement(
                offer.plan_code, offer.credits_per_purchase or offer.monthly_event_quota,
                observation, now=now,
            )
            if settlement.list_amount_minor != offer.list_amount_minor:
                return _changed()
        except ValueError:
            return Response({"detail": "A fresh exchange rate is unavailable."}, status=503)
        # An available observation near the freshness limit does not extend that limit.
        expiry = min(now + QUOTE_VALIDITY, observation.observed_at + timedelta(hours=36))
        if expiry <= now or settlement.amount_minor < 100:
            return Response({"detail": "A fresh exchange rate is unavailable."}, status=503)
        quote = UsdCheckoutQuote.objects.create(
            integration_identity=checkout_integration_identity(),
            project=project, owner=request.user, plan_code=offer.plan_code,
            bundles=offer.bundles, expires_at=expiry,
            list_amount_minor=settlement.list_amount_minor,
            plan=_terms(plans, offer, settlement.amount_minor),
            fx_source=FX_NAME, fx_ghs_per_usd=observation.ghs_per_usd,
            fx_observed_at=observation.observed_at,
        )
        return Response({
            "payment_mode": mode,
            **_shape(offer),
            "quote_id": str(quote.pk),
            "amount_minor": settlement.amount_minor,
            "currency": settlement.currency,
            "expires_at": expiry,
            "rates_attribution_url": FX_ATTRIBUTION_URL,
        }, status=201)


class UsdCheckoutView(SandboxBillingView):
    @extend_schema(request=ConfirmSerializer, responses={200: dict, 201: dict, 409: dict})
    def post(self, request, project_id):
        mode = _guard(request)
        project = _owner(request.user, project_id)
        serializer = ConfirmSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        if serializer.validated_data["payment_mode"] != mode:
            return _changed()
        quote_id = serializer.validated_data["quote_id"]
        identity = checkout_integration_identity()
        with transaction.atomic():
            lock_workspace(project.account_id)
            project = _owner(request.user, project_id)
            quote = get_object_or_404(
                UsdCheckoutQuote.objects.select_for_update(), pk=quote_id,
                project=project, owner=request.user,
            )
            if not quote.record_id and quote.integration_identity != identity:
                return _changed()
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
            record = reserve_checkout(
                project, request.user, reference="whr_" + secrets.token_hex(16),
                plan_code=quote.plan_code, plan=quote.plan, auto_renew=False,
            )
            quote.record = record
            quote.integration_identity = identity
            quote.save(update_fields=["record", "integration_identity"])
        try:
            origin = (
                PRODUCTION_CHECKOUT_ORIGIN if mode == "live"
                else settings.HOOKSTRIDE_FRONTEND_ORIGIN
            )
            reply = _paystack("/transaction/initialize", payload={
                "email": request.user.email,
                "amount": str(record.amount_minor),
                "currency": record.currency,
                "reference": record.external_id,
                "callback_url": (
                    f"{origin}/dashboard/projects/{project.pk}/billing"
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
