"""Version-one checkout intents for current prices, never a second charge ledger."""

import hashlib
import json
import re
import secrets
from datetime import timedelta
from urllib.parse import urlsplit

from django.conf import settings
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.response import Response

from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.controlplane.models import BillingRecord, ProjectSubscription
from apps.webhooks.models import Project

from .control_api import _owner
from .go_escrow_balances import outstanding_flex_credits
from .models import BillingCheckoutIntent
from .purchase_terms import (
    EVENT_PLAN_INTENT_PREFIX,
    FLEX_MAX_BUNDLES_PER_CHECKOUT,
    PAYMENT_INTENT_PREFIX,
    flex_purchase_terms,
)
from .renewal import (
    checkout_integration_identity,
    note_unissued_checkout,
    reserve_checkout,
    unresolved_workspace_event_payments,
)
from .session_authority import locked_billing_owner
from .views import _paystack, _plan_catalog

KEY_PATTERN = re.compile(r"[a-zA-Z0-9_.:-]{1,128}")
INITIALIZATION_WINDOW = timedelta(seconds=30)


class CheckoutIntentRequest(serializers.Serializer):
    plan_code = serializers.ChoiceField(choices=("flex", "team"))
    expected_amount_minor = serializers.IntegerField(min_value=100, max_value=2_147_483_647)
    currency = serializers.RegexField(r"^[A-Z]{3}$")
    expected_flex_credits = serializers.IntegerField(
        min_value=1,
        max_value=2_147_483_647,
        required=False,
    )
    expected_team_events = serializers.IntegerField(
        min_value=1,
        max_value=2_147_483_647,
        required=False,
    )
    flex_bundles = serializers.IntegerField(
        min_value=1,
        max_value=FLEX_MAX_BUNDLES_PER_CHECKOUT,
        default=1,
    )

    def validate(self, data):
        if set(self.initial_data) - self.fields.keys():
            raise ValidationError("Unknown purchase fields.")
        if data["plan_code"] == "flex":
            if "expected_flex_credits" not in data or "expected_team_events" in data:
                raise ValidationError("Confirm the displayed prepaid credit count.")
        elif "expected_flex_credits" in data or data["flex_bundles"] != 1:
            raise ValidationError("Credit bundles may only be purchased on Flex.")
        elif "expected_team_events" not in data:
            raise ValidationError("Confirm the displayed Team event allowance.")
        return data


class CheckoutIntentReceipt(serializers.Serializer):
    id = serializers.UUIDField()
    reference = serializers.CharField()
    status = serializers.ChoiceField(
        choices=(
            "initializing",
            "unconfirmed",
            "requires_payment",
            "expired",
            BillingRecord.Status.PENDING,
            BillingRecord.Status.SUCCEEDED,
            BillingRecord.Status.FAILED,
            BillingRecord.Status.ABANDONED,
            BillingRecord.Status.REFUNDED,
            "review_required",
            "paid_pending_activation",
            "activation_review_required",
        ),
    )
    plan_code = serializers.ChoiceField(choices=("flex", "team", "custom"))
    amount_minor = serializers.IntegerField(min_value=100)
    currency = serializers.CharField(min_length=3, max_length=3)
    authorization_url = serializers.URLField(allow_null=True)
    created_at = serializers.DateTimeField()
    purchase_id = serializers.UUIDField(required=False)


def _digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _request_key(request):
    key = request.headers.get("Idempotency-Key", "")
    if not KEY_PATTERN.fullmatch(key):
        raise ValidationError("A valid Idempotency-Key header is required.")
    return _digest(key)


def _safe_checkout_url(reply):
    url = reply["authorization_url"]
    if not isinstance(url, str) or len(url) > 2048 or any(ord(ch) < 33 for ch in url):
        raise ValueError("Invalid payment link.")
    parsed = urlsplit(url)
    host = parsed.hostname
    if (
        parsed.scheme != "https"
        or not host
        or not parsed.path.startswith("/")
        or parsed.username
        or parsed.password
        or parsed.fragment
        or parsed.port not in (None, 443)
        or not (host == "paystack.com" or host.endswith(".paystack.com"))
    ):
        raise ValueError("Invalid payment link.")
    return url


def _intent_scope(project, owner):
    return BillingCheckoutIntent.objects.select_related("charge").filter(
        subscription_id=project.subscription.pk,
        owner=owner,
        charge__subscription_id=project.subscription.pk,
        charge__provider=BillingRecord.Provider.DIRECT,
    )


def _active_owner_project(request, project_id):
    project = _owner(request.user, project_id)
    if project.environment != Project.Environment.PRODUCTION:
        raise NotFound()
    return project


@transaction.atomic
def _visible_receipt(request, project_id, intent_id, *, workspace_id=None):
    # Recheck owner and persisted token before disclosing payment links, including
    # a provider result that arrived after this session was revoked or expired.
    project = locked_billing_owner(
        request.user, request.auth, project_id, workspace_id=workspace_id
    )
    intent = get_object_or_404(_intent_scope(project, request.user), pk=intent_id)
    return _receipt(intent, checkout_integration_identity())


def _check_new_purchase(project, data):
    code = data["plan_code"]
    plan = _plan_catalog().get(code)
    if code == "flex" and plan:
        plan = flex_purchase_terms(plan, data["flex_bundles"])
    if (
        not plan
        or plan["amount_minor"] != data["expected_amount_minor"]
        or plan["currency"] != data["currency"]
        or (code == "flex" and plan["credits_per_purchase"] != data["expected_flex_credits"])
        or (
            code == "team"
            and (
                plan["billing_kind"] != "period"
                or plan["monthly_event_quota"] != data["expected_team_events"]
            )
        )
    ):
        return None
    sub = project.subscription
    if sub.provider not in (
        ProjectSubscription.Provider.DIRECT,
        ProjectSubscription.Provider.MANUAL,
    ):
        raise PermissionDenied("Switch billing providers before checkout.")
    if (
        sub.plan_code == "flex"
        and code != "flex"
        and (
            outstanding_flex_credits(sub.pk) or int((sub.metadata or {}).get("flex_credits", 0)) > 0
        )
    ):
        raise PermissionDenied("Use existing Flex credits before switching plans.")
    if (
        sub.status == ProjectSubscription.Status.ACTIVE
        and sub.current_period_end
        and sub.current_period_end > timezone.now()
        and sub.plan_code != code
    ):
        raise PermissionDenied("A prepaid plan is still active.")
    return plan


def _receipt(intent, identity=None):
    record = intent.charge
    state = record.customer_status
    authorization_url = None
    purchase_id = None
    if (
        record.external_id.startswith(EVENT_PLAN_INTENT_PREFIX)
        and state == BillingRecord.Status.SUCCEEDED
    ):
        from .event_plan_authority import event_plan_paid_receipt

        state, purchase_id = event_plan_paid_receipt(record)
    elif record.plan_code == "custom" and state == BillingRecord.Status.SUCCEEDED:
        from apps.billing.custom_periods import custom_paid_receipt_status

        state = custom_paid_receipt_status(record)
    if state == "unverified":
        if record.checkout_absent_at is not None and identity == intent.integration_identity:
            state = "expired"
        elif not identity or identity != intent.integration_identity:
            state = "unconfirmed"
        elif intent.state == BillingCheckoutIntent.State.READY:
            if record.external_id.startswith(EVENT_PLAN_INTENT_PREFIX):
                from .event_plan_authority import event_plan_link_eligible

                if event_plan_link_eligible(intent):
                    state = "requires_payment"
                    authorization_url = intent.authorization_url
                else:
                    state = "unconfirmed"
            elif record.plan_code == "custom":
                from .custom_checkout import custom_intent_link_eligible

                if custom_intent_link_eligible(intent):
                    state = "requires_payment"
                    authorization_url = intent.authorization_url
                else:
                    state = "unconfirmed"
            else:
                state = "requires_payment"
                authorization_url = intent.authorization_url
        elif (
            intent.state == BillingCheckoutIntent.State.INITIALIZING
            and intent.created_at + INITIALIZATION_WINDOW > timezone.now()
        ):
            state = intent.state
        else:
            state = "unconfirmed"
    result = {
        "id": str(intent.pk),
        "reference": record.external_id,
        "status": state,
        "plan_code": record.plan_code,
        "amount_minor": record.amount_minor,
        "currency": record.currency,
        "authorization_url": authorization_url,
        "created_at": intent.created_at,
    }
    if purchase_id is not None:
        result["purchase_id"] = purchase_id
    return result


class PaymentIntentBase(ControlPlaneAuthenticatedView):
    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "private, no-store"
        return response


class BillingPaymentIntentView(PaymentIntentBase):
    @extend_schema(
        request=CheckoutIntentRequest,
        parameters=[
            OpenApiParameter("Idempotency-Key", str, OpenApiParameter.HEADER, required=True)
        ],
        responses={
            200: CheckoutIntentReceipt,
            201: CheckoutIntentReceipt,
            202: CheckoutIntentReceipt,
            409: dict,
        },
    )
    def post(self, request, project_id):
        project = _active_owner_project(request, project_id)
        serializer = CheckoutIntentRequest(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        key = _request_key(request)
        fingerprint = _digest(json.dumps(data, sort_keys=True, separators=(",", ":")))
        workspace = project.account_id
        identity = checkout_integration_identity()
        origin = settings.HOOKSTRIDE_FRONTEND_ORIGIN.rstrip("/")
        with transaction.atomic():
            project = locked_billing_owner(
                request.user, request.auth, project_id, workspace_id=workspace
            )
            intents = _intent_scope(project, request.user)
            prior = intents.filter(key_digest=key).first()
            if prior is not None:
                if prior.request_digest != fingerprint:
                    return Response({"code": "IDEMPOTENCY_KEY_CONFLICT"}, status=409)
                return Response(_receipt(prior, identity))
            if not identity or urlsplit(origin).scheme != "https" or not urlsplit(origin).hostname:
                return Response({"detail": "Checkout is not configured."}, status=503)
            try:
                plan = _check_new_purchase(project, data)
            except ValueError:
                return Response({"detail": "Purchase terms are unavailable."}, status=503)
            if plan is None:
                return Response(
                    {"detail": "Purchase terms changed. Refresh billing before confirming."},
                    status=409,
                )
            if unresolved_workspace_event_payments(workspace).exists():
                return Response(
                    {
                        "code": "PAYMENT_AWAITING_VERIFICATION",
                        "detail": "Resolve the existing workspace purchase before retrying.",
                    },
                    status=409,
                )
            charge = reserve_checkout(
                project,
                request.user,
                reference=PAYMENT_INTENT_PREFIX + secrets.token_hex(16),
                plan_code=data["plan_code"],
                plan=plan,
            )
            intent = BillingCheckoutIntent.objects.create(
                charge=charge,
                subscription=project.subscription,
                owner=request.user,
                key_digest=key,
                request_digest=fingerprint,
                integration_identity=identity,
            )
            # A crash before persisting a returned link has an unknown outcome.
            # Only the original verified integration can later prove absence.
            note_unissued_checkout(charge.external_id, identity)

        try:
            if identity != checkout_integration_identity():
                raise ValueError("Payment integration changed.")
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
                raise ValueError("Mismatched payment reference.")
            url = _safe_checkout_url(reply)
        except AttributeError, KeyError, TypeError, ValueError:
            BillingCheckoutIntent.objects.filter(pk=intent.pk).update(
                state=BillingCheckoutIntent.State.UNCONFIRMED,
            )
            return Response(
                _visible_receipt(request, project_id, intent.pk, workspace_id=workspace), status=202
            )

        # Do not acquire the workspace lock after acquiring the charge lock:
        # reconciliation is independently authoritative and can win the race.
        with transaction.atomic():
            charge = BillingRecord.objects.select_for_update().get(pk=charge.pk)
            intent.charge = charge
            if (
                charge.customer_status == "unverified"
                and charge.checkout_absent_at is None
                and identity == checkout_integration_identity()
            ):
                intent.state = BillingCheckoutIntent.State.READY
                intent.authorization_url = url
                intent.save(update_fields=["state", "authorization_url"])
                charge.unissued_checkout_identity = ""
                charge.save(update_fields=["unissued_checkout_identity"])
            else:
                intent.state = BillingCheckoutIntent.State.UNCONFIRMED
                intent.save(update_fields=["state"])
        return Response(
            _visible_receipt(request, project_id, intent.pk, workspace_id=workspace), status=201
        )


class BillingPaymentIntentDetailView(PaymentIntentBase):
    @extend_schema(responses={200: CheckoutIntentReceipt, 404: dict})
    def get(self, request, project_id, intent_id):
        return Response(_visible_receipt(request, project_id, intent_id))
