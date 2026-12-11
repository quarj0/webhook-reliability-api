"""USD list prices and exact, owner-approved GHS charges."""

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
from rest_framework.exceptions import APIException, NotFound, PermissionDenied, ValidationError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle, UserRateThrottle
from rest_framework.views import APIView

from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.controlplane.models import BillingRecord, ProjectSubscription, UsdCheckoutQuote

from .checkout_mode import checkout_lane, checkout_mode, paystack_key_fingerprint
from .control_api import _owner
from .purchase_terms import TEAM_PERIOD_DAYS, snapshot_purchase_terms
from .usd_fx import FX_ATTRIBUTION_URL, FX_NAME, observed_rate
from .usd_pricing import (
    FLEX_ADDITIONAL_BUNDLE_USD_CENTS,
    FLEX_MAX_BUNDLES_PER_CHECKOUT,
    quote_offer,
    usd_offers,
)
from .views import _paystack, _plan_catalog

QUOTE_VALIDITY = timedelta(minutes=10)
MAX_OBSERVATION_AGE = timedelta(hours=36)


class CheckoutUnavailable(APIException):
    status_code = 503
    default_detail = "Checkout is temporarily unavailable."


class QuoteSerializer(serializers.Serializer):
    plan_code = serializers.ChoiceField(choices=("flex", "team"))
    flex_bundles = serializers.IntegerField(
        min_value=1, max_value=FLEX_MAX_BUNDLES_PER_CHECKOUT, default=1,
    )


class ConfirmSerializer(serializers.Serializer):
    quote_id = serializers.UUIDField()


class QuoteRate(UserRateThrottle):
    scope = "usd_checkout_quote"

    def get_rate(self):
        return "30/min"


def _guard():
    if checkout_mode() == "legacy":
        raise NotFound()
    lane = checkout_lane()
    if lane is None:
        raise CheckoutUnavailable()
    # Operators must separately prove the old writers were drained; local
    # abandoned/failed rows do not prove that the provider cannot settle.
    if lane == "live" and (
        os.getenv("BILLING_PLANS_JSON", "").strip()
        or BillingRecord.objects.filter(
            provider=BillingRecord.Provider.DIRECT,
            purchase_terms__isnull=True,
        )
        .exclude(status__in=("succeeded", "refunded"))
        .exists()
    ):
        raise CheckoutUnavailable()
    return lane


def _catalog():
    try:
        plans = _plan_catalog()
        flex, team = plans["flex"], plans["team"]
        if flex["currency"] != "GHS" or team["currency"] != "GHS":
            raise ValueError("Unsupported settlement currency.")
        return plans, usd_offers(flex, team)
    except (KeyError, ValueError) as exc:
        raise CheckoutUnavailable() from exc


def _terms(plans, offer, amount_minor):
    return snapshot_purchase_terms({
        **plans[offer.plan_code],
        "amount_minor": amount_minor,
        "currency": "GHS",
        "credits_per_purchase": offer.credits_per_purchase,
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


def _offer(offers, code, bundles):
    return next((
        item for item in offers
        if (item.plan_code, item.bundles) == (code, bundles)
    ), None)


def _changed():
    return Response(
        {"detail": "Checkout quote changed or expired. Request a new quote."},
        status=409,
    )


def _pending():
    return Response(
        {"detail": "Checkout not confirmed. Check billing history before retrying."},
        status=503,
    )


class PrivateBillingView(ControlPlaneAuthenticatedView):
    throttle_classes = (QuoteRate,)

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "private, no-store"
        return response


class UsdQuoteView(PrivateBillingView):
    @extend_schema(responses={200: dict})
    def get(self, request, project_id):
        lane = _guard()
        _owner(request.user, project_id)
        _, offers = _catalog()
        return Response({
            "offers": [_shape(offer) for offer in offers],
            "settlement_currency": "GHS",
            "rates_attribution_url": FX_ATTRIBUTION_URL,
            "auto_renew": False,
            "test_mode": lane == "test",
        })

    @extend_schema(request=QuoteSerializer, responses={201: dict, 503: dict})
    def post(self, request, project_id):
        lane = _guard()
        project = _owner(request.user, project_id)
        form = QuoteSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        data = form.validated_data
        plans, offers = _catalog()
        offer = _offer(offers, data["plan_code"], data["flex_bundles"])
        if offer is None:
            raise ValidationError({"detail": "Unsupported plan or quantity."})
        try:
            observation = observed_rate()
            now = timezone.now()
            settlement = quote_offer(offer, observation, now=now)
        except ValueError:
            return Response({"detail": "A fresh exchange rate is unavailable."}, status=503)
        expiry = min(now + QUOTE_VALIDITY, observation.observed_at + MAX_OBSERVATION_AGE)
        if expiry <= now or settlement.amount_minor < 100:
            return Response({"detail": "A fresh exchange rate is unavailable."}, status=503)
        expired = UsdCheckoutQuote.objects.filter(
            owner=request.user, record__isnull=True, expires_at__lt=now - timedelta(days=1),
        ).order_by("expires_at").values_list("pk", flat=True)[:20]
        UsdCheckoutQuote.objects.filter(pk__in=list(expired), record__isnull=True).delete()
        quote = UsdCheckoutQuote.objects.create(
            project=project, owner=request.user, plan_code=offer.plan_code,
            bundles=offer.bundles, expires_at=expiry,
            list_amount_minor=settlement.list_amount_minor,
            plan=_terms(plans, offer, settlement.amount_minor),
            fx_source=FX_NAME, fx_ghs_per_usd=observation.ghs_per_usd,
            fx_observed_at=observation.observed_at,
            integration_identity=paystack_key_fingerprint(),
        )
        return Response({
            **_shape(offer),
            "quote_id": str(quote.pk),
            "amount_minor": settlement.amount_minor,
            "currency": settlement.currency,
            "expires_at": expiry,
            "rates_attribution_url": FX_ATTRIBUTION_URL,
            "test_mode": lane == "test",
        }, status=201)


class UsdCheckoutView(PrivateBillingView):
    @extend_schema(request=ConfirmSerializer, responses={200: dict, 201: dict, 409: dict})
    def post(self, request, project_id):
        _guard()
        project = _owner(request.user, project_id)
        serializer = ConfirmSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        quote_id = serializer.validated_data["quote_id"]
        with transaction.atomic():
            # Serializes all quote reservations per subscription. The USD
            # rollback procedures independently drain legacy write replicas.
            subscription = ProjectSubscription.objects.select_for_update().get(project=project)
            project = _owner(request.user, project_id)
            quote = get_object_or_404(
                UsdCheckoutQuote.objects.select_for_update(), pk=quote_id,
                project=project, owner=request.user,
            )
            if quote.integration_identity != paystack_key_fingerprint():
                return _pending() if quote.record_id else _changed()
            if quote.record_id:
                record = BillingRecord.objects.get(pk=quote.record_id)
                if record.status != BillingRecord.Status.PENDING:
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
            offer = _offer(offers, quote.plan_code, quote.bundles)
            if (
                offer is None or offer.list_amount_minor != quote.list_amount_minor
                or _terms(plans, offer, quote.plan["amount_minor"]) != quote.plan
            ):
                return _changed()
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
            if BillingRecord.objects.filter(
                subscription=subscription, provider=BillingRecord.Provider.DIRECT,
                status=BillingRecord.Status.PENDING,
            ).exists():
                return _pending()
            record = BillingRecord.objects.create(
                subscription=subscription,
                provider=BillingRecord.Provider.DIRECT,
                external_id="whr_" + secrets.token_hex(16),
                plan_code=quote.plan_code,
                amount_minor=quote.plan["amount_minor"],
                currency="GHS",
                purchase_terms=quote.plan,
                status=BillingRecord.Status.PENDING,
                occurred_at=now,
            )
            quote.record = record
            quote.save(update_fields=["record"])
        try:
            reply = _paystack("/transaction/initialize", payload={
                "email": request.user.email,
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
            # A timeout may mean Paystack initialized the charge; keep the
            # reservation and never initialize again for the same quote.
            return _pending()
        UsdCheckoutQuote.objects.filter(pk=quote.pk).update(authorization_url=url)
        _owner(request.user, project_id)
        return Response({
            "authorization_url": url, "reference": record.external_id,
        }, status=201)


class PublicOffersRate(AnonRateThrottle):
    scope = "public_usd_offers"

    def get_rate(self):
        return "120/min"


class PublicUsdOffersView(APIView):
    authentication_classes = ()
    permission_classes = (AllowAny,)
    throttle_classes = (PublicOffersRate,)

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "no-store"
        return response

    @extend_schema(responses={200: dict, 404: dict, 503: dict})
    def get(self, request):
        # Marketing can use this only when live purchases use the USD contract.
        # The test lane and legacy deployments never advertise production USD.
        if checkout_mode() == "legacy" or checkout_lane() == "test":
            raise NotFound()
        if _guard() != "live":
            raise CheckoutUnavailable()
        _, offers = _catalog()
        free = settings.HOOKSTRIDE_FREE_PLAN.get("monthly_event_quota")
        flex = _offer(offers, "flex", 1)
        team = _offer(offers, "team", 1)
        if type(free) is not int or not 1 <= free <= 2_147_483_647 or flex is None or team is None:
            raise CheckoutUnavailable()
        return Response({
            "schema_version": 1,
            "list_currency": "USD",
            "settlement_currency": "GHS",
            "free": {"monthly_event_quota": free},
            "flex": {
                "first_bundle_minor": flex.list_amount_minor,
                "additional_bundle_minor": FLEX_ADDITIONAL_BUNDLE_USD_CENTS,
                "credits_per_bundle": flex.credits_per_purchase,
            },
            "team": {
                "amount_minor": team.list_amount_minor,
                "period_days": TEAM_PERIOD_DAYS,
                "event_quota": team.monthly_event_quota,
            },
        })
