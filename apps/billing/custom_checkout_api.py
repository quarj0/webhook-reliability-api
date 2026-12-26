"""Owner-scoped, prepaid Custom checkout with no client-supplied price or FX."""

import hashlib
import secrets
from datetime import timedelta
from urllib.parse import urlsplit

from django.conf import settings
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from apps.controlplane.models import BillingRecord

from .custom_checkout import (
    WINDOW,
    current_policy,
    decode_preview,
    digest,
    payable,
    plan_snapshot,
    priced_amount,
    terms_for,
)
from .custom_periods import active_custom_period, paid_period_state, pending_custom_period
from .models import BillingCheckoutIntent, CustomCheckoutQuote
from .payment_intents_api import (
    CheckoutIntentReceipt,
    PaymentIntentBase,
    _intent_scope,
    _receipt,
    _request_key,
    _safe_checkout_url,
    _visible_receipt,
)
from .purchase_terms import PAYMENT_INTENT_PREFIX
from .renewal import (
    checkout_integration_identity,
    note_unissued_checkout,
    reserve_checkout,
    unresolved_workspace_event_payments,
)
from .session_authority import locked_billing_owner
from .usd_fx import observed_rate
from .views import _paystack


class StrictInput(serializers.Serializer):
    def validate(self, data):
        if set(self.initial_data) - self.fields.keys():
            raise ValidationError("Unknown checkout fields.")
        return data


class CustomQuoteInput(StrictInput):
    preview_quote = serializers.CharField(max_length=6144)


class CustomAcceptInput(StrictInput):
    quote_id = serializers.UUIDField()
    terms_digest = serializers.RegexField(r"^[a-f0-9]{64}$")
    terms_version = serializers.CharField(max_length=64)
    expected_amount_minor = serializers.IntegerField(min_value=100, max_value=2_147_483_647)
    currency = serializers.RegexField(r"^GHS$")
    accepted = serializers.BooleanField()

    def validate(self, data):
        data = super().validate(data)
        if self.initial_data.get("accepted") is not True:
            raise ValidationError("Explicit purchase acceptance is required.")
        if type(self.initial_data.get("expected_amount_minor")) is not int:
            raise ValidationError("Confirm the exact integer settlement amount.")
        return data


def unavailable():
    return Response(
        {
            "code": "CUSTOM_CHECKOUT_UNAVAILABLE",
            "payment_available": False,
            "detail": "Custom checkout requires verified settlement and delivery authority.",
        },
        status=503,
    )


def changed():
    return Response(
        {"code": "CUSTOM_QUOTE_CHANGED", "detail": "Refresh and confirm the exact new quote."},
        status=409,
    )


def pending():
    return Response(
        {
            "code": "PAYMENT_AWAITING_VERIFICATION",
            "detail": "Resolve the existing workspace purchase before retrying.",
        },
        status=409,
    )


def quote_response(quote, status=200):
    return Response(
        {
            **terms_for(quote),
            "quote_id": str(quote.pk),
            "terms_digest": quote.terms_digest,
            "payment_available": True,
        },
        status=status,
    )


class CustomCheckoutQuoteView(PaymentIntentBase):
    @extend_schema(
        request=CustomQuoteInput,
        responses={200: dict, 201: dict, 400: dict, 409: dict, 503: dict},
    )
    def post(self, request, project_id):
        serializer = CustomQuoteInput(data=request.data)
        serializer.is_valid(raise_exception=True)
        token = serializer.validated_data["preview_quote"]
        preview_digest = hashlib.sha256(token.encode()).hexdigest()
        with transaction.atomic():
            project = locked_billing_owner(request.user, request.auth, project_id)
            now = timezone.now()
            selection, preview_expiry = decode_preview(token, project, request.user, now)
            policy = current_policy(now, lock=True)
            if not payable(project, policy, selection, now):
                return unavailable()
            policy_id = policy.pk
            workspace_id = project.account_id
            prior = CustomCheckoutQuote.objects.filter(
                preview_digest=preview_digest,
                workspace_id=workspace_id,
                project=project,
                owner=request.user,
            ).first()
            if prior:
                if prior.policy_id != policy_id or prior.expires_at <= now or prior.intent_id:
                    return changed()
                if prior.terms_digest != digest(terms_for(prior)):
                    return changed()
                return quote_response(prior)
        # No external rate observation while holding owner/workspace locks.
        try:
            observation = observed_rate()
        except ValueError:
            return unavailable()
        with transaction.atomic():
            project = locked_billing_owner(
                request.user,
                request.auth,
                project_id,
                workspace_id=workspace_id,
            )
            now = timezone.now()
            selection, preview_expiry = decode_preview(token, project, request.user, now)
            policy = current_policy(now, lock=True)
            if not payable(project, policy, selection, now) or policy.pk != policy_id:
                return unavailable()
            try:
                amount = priced_amount(selection["amount_cents"], observation, now)
            except ValueError:
                return unavailable()
            expiry = min(
                now + WINDOW,
                preview_expiry,
                policy.effective_until,
                observation.observed_at + timedelta(hours=36),
            )
            if expiry <= now:
                return unavailable()
            prior = CustomCheckoutQuote.objects.filter(
                preview_digest=preview_digest,
                workspace_id=workspace_id,
                project=project,
                owner=request.user,
            ).first()
            if prior:
                if prior.policy_id != policy_id or prior.expires_at <= now or prior.intent_id:
                    return changed()
                if prior.terms_digest != digest(terms_for(prior)):
                    return changed()
                return quote_response(prior)
            quote = CustomCheckoutQuote(
                workspace_id=workspace_id,
                project=project,
                owner=request.user,
                policy=policy,
                preview_digest=preview_digest,
                owner_identity=str(request.user.pk),
                selection=selection,
                amount_usd_cents=selection["amount_cents"],
                amount_minor=amount,
                currency=policy.settlement_currency,
                fx_ghs_per_usd=observation.ghs_per_usd,
                fx_observed_at=observation.observed_at,
                issued_at=now,
                expires_at=expiry,
            )
            terms = terms_for(quote)
            quote.terms_digest = digest(terms)
            quote.save()
            # Returned exact settlement is a quote, not authorization or payment.
            return quote_response(quote, status=201)


class CustomPaymentIntentView(PaymentIntentBase):
    @extend_schema(
        request=CustomAcceptInput,
        parameters=[
            OpenApiParameter("Idempotency-Key", str, OpenApiParameter.HEADER, required=True)
        ],
        responses={
            200: CheckoutIntentReceipt,
            201: CheckoutIntentReceipt,
            202: CheckoutIntentReceipt,
            409: dict,
            503: dict,
        },
    )
    def post(self, request, project_id):
        serializer = CustomAcceptInput(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        fingerprint = digest({**data, "quote_id": str(data["quote_id"])})
        key = _request_key(request)
        origin = settings.HOOKSTRIDE_FRONTEND_ORIGIN.rstrip("/")
        with transaction.atomic():
            project = locked_billing_owner(request.user, request.auth, project_id)
            workspace_id = project.account_id
            identity = checkout_integration_identity()
            quote = get_object_or_404(
                CustomCheckoutQuote.objects.select_for_update().select_related("policy"),
                pk=data["quote_id"],
                workspace_id=workspace_id,
                project=project,
                owner=request.user,
            )
            intents = _intent_scope(project, request.user)
            prior = intents.filter(key_digest=key).first()
            if prior is not None:
                if prior.request_digest != fingerprint or quote.intent_id != prior.pk:
                    return Response({"code": "IDEMPOTENCY_KEY_CONFLICT"}, status=409)
                return Response(_receipt(prior, identity))
            if quote.intent_id is not None:
                return Response({"code": "QUOTE_ALREADY_RESERVED"}, status=409)
            now = timezone.now()
            policy = current_policy(now, lock=True)
            if (
                quote.expires_at <= now
                or quote.terms_digest != digest(terms_for(quote))
                or quote.terms_digest != data["terms_digest"]
                or quote.policy.terms_version != data["terms_version"]
                or quote.amount_minor != data["expected_amount_minor"]
                or quote.currency != data["currency"]
                or quote.selection["catalog_revision"] != quote.policy.catalog_revision
            ):
                return changed()
            parsed = urlsplit(origin)
            if (
                not payable(project, policy, quote.selection, now)
                or policy.pk != quote.policy_id
                or not identity
                or parsed.scheme != "https"
                or not parsed.hostname
                or parsed.username
                or parsed.password
                or parsed.query
                or parsed.fragment
                or parsed.path not in ("", "/")
            ):
                return unavailable()
            if unresolved_workspace_event_payments(workspace_id).exists():
                return pending()
            charge = reserve_checkout(
                project,
                request.user,
                reference=PAYMENT_INTENT_PREFIX + secrets.token_hex(16),
                plan_code="custom",
                plan=plan_snapshot(quote),
                auto_renew=False,
            )
            intent = BillingCheckoutIntent.objects.create(
                charge=charge,
                subscription=project.subscription,
                owner=request.user,
                key_digest=key,
                request_digest=fingerprint,
                integration_identity=identity,
            )
            quote.intent = intent
            quote.save(update_fields=["intent"])
            note_unissued_checkout(charge.external_id, identity)

        try:
            with transaction.atomic():
                project = locked_billing_owner(
                    request.user,
                    request.auth,
                    project_id,
                    workspace_id=workspace_id,
                )
                now = timezone.now()
                policy = current_policy(now, lock=True)
                if (
                    identity != checkout_integration_identity()
                    or quote.expires_at <= now
                    or policy is None
                    or policy.pk != quote.policy_id
                    or not payable(project, policy, quote.selection, now)
                ):
                    raise ValueError("Payment authority changed.")
            reply = _paystack(
                "/transaction/initialize",
                payload={
                    "email": request.user.email,
                    "amount": str(charge.amount_minor),
                    "currency": charge.currency,
                    "reference": charge.external_id,
                    "callback_url": f"{origin}/dashboard/projects/{project.pk}/billing",
                },
            )
            if reply.get("reference") != charge.external_id:
                raise ValueError("Unrelated payment reference.")
            url = _safe_checkout_url(reply)
        except AttributeError, KeyError, TypeError, ValueError:
            BillingCheckoutIntent.objects.filter(pk=intent.pk).update(
                state=BillingCheckoutIntent.State.UNCONFIRMED,
            )
            return Response(
                _visible_receipt(request, project_id, intent.pk, workspace_id=workspace_id),
                status=202,
            )
        with transaction.atomic():
            charge = BillingRecord.objects.select_for_update().get(pk=charge.pk)
            intent.charge = charge
            if (
                charge.customer_status == "unverified"
                and charge.checkout_absent_at is None
                and identity == checkout_integration_identity()
                and quote.expires_at > timezone.now()
            ):
                intent.state = BillingCheckoutIntent.State.READY
                intent.authorization_url = url
                intent.save(update_fields=["state", "authorization_url"])
            else:
                intent.state = BillingCheckoutIntent.State.UNCONFIRMED
                intent.save(update_fields=["state"])
            # The provider issued an exact checkout even when we cannot expose it.
            charge.unissued_checkout_identity = ""
            charge.save(update_fields=["unissued_checkout_identity"])
        return Response(
            _visible_receipt(request, project_id, intent.pk, workspace_id=workspace_id),
            status=201,
        )


class CustomPaidPeriodView(PaymentIntentBase):
    @extend_schema(responses={200: dict})
    def get(self, request, project_id):
        with transaction.atomic():
            project = locked_billing_owner(request.user, request.auth, project_id)
            period = active_custom_period(project.account_id) or pending_custom_period(
                project.account_id
            )
            if period is None:
                return Response({"active": False, "plan": "custom", "status": "inactive"})
            state = paid_period_state(period)
            return Response(
                {
                    "active": state == "succeeded",
                    "status": "active" if state == "succeeded" else state,
                    "plan": "custom",
                    "period_id": str(period.pk),
                    "starts_at": period.starts_at,
                    "ends_at": period.ends_at,
                    "verified_at": period.verified_at,
                    "activation_deadline": period.activation_deadline,
                    "credit_units": period.credit_units,
                    "workspace_projects": period.project_limit,
                    "retention_days": period.retention_days,
                    "delivery_capacity_per_second": period.delivery_capacity_per_second,
                    "credit_unit_policy_id": period.payload_policy,
                    "auto_renew": False,
                }
            )
