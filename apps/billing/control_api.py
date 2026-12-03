"""Owner-only, project-isolated payment and subscription Control API."""

import secrets
from urllib.parse import urlsplit

from django.conf import settings
from django.core.cache import cache
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response

from apps.billing.go_escrow_balances import outstanding_flex_credits
from apps.billing.renewal import (
    cancel_renewal,
    checkout_integration_identity,
    note_unissued_checkout,
    pending_renewal,
    renewal_available,
    reserve_checkout,
)
from apps.billing.views import _paystack, _plan_catalog, _reconcile_verified_payment
from apps.billing.workspace_entitlements import flex_credits
from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.controlplane.models import (
    AccountMembership,
    BillingRecord,
    BillingRefund,
    ProjectSubscription,
)
from apps.webhooks.allowances import usage_snapshot
from apps.webhooks.models import Project


class CheckoutSerializer(serializers.Serializer):
    plan_code = serializers.CharField(max_length=80)
    auto_renew = serializers.BooleanField(default=False)
    expected_plan_amount_minor = serializers.IntegerField(min_value=0, required=False)
    expected_plan_currency = serializers.CharField(min_length=3, max_length=3, required=False)


class VerifySerializer(serializers.Serializer):
    reference = serializers.CharField(min_length=12, max_length=100)


def _owner(user, project_id):
    return get_object_or_404(
        Project.objects.select_related("account", "subscription"),
        pk=project_id,
        is_active=True,
        account__is_active=True,
        account__memberships__user=user,
        account__memberships__is_active=True,
        account__memberships__role=AccountMembership.Role.OWNER,
    )


class BillingOverviewView(ControlPlaneAuthenticatedView):
    @extend_schema(responses={200: dict})
    def get(self, request, project_id):
        project = _owner(request.user, project_id)
        subscription = project.subscription
        # A billing history read never contacts the payment provider.
        # New checkouts are confirmed through their return flow or webhook.
        records = BillingRecord.objects.filter(
            subscription=subscription,
        ).order_by(
            "-created_at"
        )[:50]
        refunds = BillingRefund.objects.filter(
            billing_record__subscription=subscription,
        ).select_related("billing_record").order_by("-updated_at")[:50]
        return Response(
            {
                "refunds": [
                    {
                        "id": str(refund.id),
                        "payment_reference": refund.billing_record.external_id,
                        "refund_reference": refund.refund_reference,
                        "amount_minor": refund.amount_minor,
                        "currency": refund.currency,
                        "status": refund.status,
                        "requires_review": refund.requires_review,
                        "entitlement_adjusted": refund.entitlement_adjusted,
                        "updated_at": refund.updated_at,
                    }
                    for refund in refunds
                ],
                "workspace_allowance": usage_snapshot(project),
                "subscription": {
                    "plan_code": subscription.plan_code,
                    "provider": subscription.provider,
                    "status": subscription.status,
                    "current_period_end": subscription.current_period_end,
                    "auto_renew_available": renewal_available(),
                    "auto_renew": bool((subscription.metadata or {}).get("renewal_token")),
                    "renewal_pending": pending_renewal(subscription),
                    "renewal_consent_pending": bool(
                        (subscription.metadata or {}).get("renewal_reference")
                    ),
                    "flex_credits": max(
                        0, flex_credits(subscription) - outstanding_flex_credits(subscription.pk),
                    ),
                },
                "plans": _plan_catalog(),
                "plan_quote_verification": True,
                "records": [
                    {
                        "reference": record.external_id,
                        "plan_code": record.plan_code,
                        "amount_minor": record.amount_minor,
                        "currency": record.currency,
                        "status": record.customer_status,
                        "created_at": record.created_at,
                    }
                    for record in records
                ],
            }
        )


class BillingCheckoutView(ControlPlaneAuthenticatedView):
    @extend_schema(request=CheckoutSerializer, responses={201: dict})
    def post(self, request, project_id):
        project = _owner(request.user, project_id)
        serializer = CheckoutSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        code = serializer.validated_data["plan_code"]
        plan = _plan_catalog().get(code)
        if not plan:
            raise ValidationError({"plan_code": "Unknown plan."})
        quote = serializer.validated_data
        if (
            ("expected_plan_amount_minor" in quote or "expected_plan_currency" in quote)
            and (quote.get("expected_plan_amount_minor") != plan["amount_minor"]
                 or quote.get("expected_plan_currency") != plan["currency"])
        ):
            return Response({
                "detail": "Plan quote changed. Refresh billing before purchasing.",
            }, status=409)
        subscription = project.subscription
        if subscription.provider not in (
            ProjectSubscription.Provider.DIRECT,
            ProjectSubscription.Provider.MANUAL,
        ):
            raise PermissionDenied("Switch billing providers before checkout.")
        if (
            subscription.plan_code == "flex"
            and code != "flex"
            and int((subscription.metadata or {}).get("flex_credits", 0)) > 0
        ):
            raise PermissionDenied("Use Flex credits before switching plans.")
        from django.utils import timezone

        if (
            subscription.status == ProjectSubscription.Status.ACTIVE
            and subscription.current_period_end
            and subscription.current_period_end > timezone.now()
            and subscription.plan_code != code
        ):
            raise PermissionDenied("A prepaid plan is still active.")
        frontend_origin = getattr(settings, "HOOKSTRIDE_FRONTEND_ORIGIN", "").rstrip(
            "/"
        )
        if (
            not frontend_origin
            or not settings.PAYSTACK_SECRET_KEY
            or urlsplit(frontend_origin).scheme != "https"
            or not urlsplit(frontend_origin).hostname
        ):
            return Response(
                {"detail": "Checkout is not configured."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        reference = "whr_" + secrets.token_hex(16)
        identity = checkout_integration_identity()
        reserve_checkout(
            project, request.user, reference=reference, plan_code=code, plan=plan,
            auto_renew=serializer.validated_data["auto_renew"],
        )
        try:
            reply = _paystack(
                "/transaction/initialize",
                payload={
                    "email": request.user.email,
                    "amount": str(plan["amount_minor"]),
                    "currency": plan["currency"],
                    "reference": reference,
                    "callback_url": (
                        f"{frontend_origin}/dashboard/projects/{project.pk}/billing"
                    ),
                },
            )
            url = reply["authorization_url"]
            parsed = urlsplit(url)
            if (
                parsed.scheme != "https"
                or not parsed.hostname
                or not (
                    parsed.hostname == "paystack.com"
                    or parsed.hostname.endswith(".paystack.com")
                )
            ):
                raise ValueError("Invalid Paystack checkout URL.")
        except (KeyError, ValueError, TypeError):
            note_unissued_checkout(reference, identity)
            # The checkout request may have reached Paystack. Reconcile its
            # existing reference; never manufacture a provider failure.
            return Response(
                {"detail": "Payment provider is unavailable. Try again later."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        return Response(
            {"authorization_url": url, "reference": reference},
            status=status.HTTP_201_CREATED,
        )


class BillingRenewalView(ControlPlaneAuthenticatedView):
    @extend_schema(request=None, responses={200: dict})
    def delete(self, request, project_id):
        project = _owner(request.user, project_id)
        cancel_renewal(project)
        return Response({
            "auto_renew": False, "renewal_pending": pending_renewal(project.subscription),
        })


class BillingVerifyView(ControlPlaneAuthenticatedView):
    @extend_schema(request=VerifySerializer, responses={200: dict})
    def post(self, request, project_id):
        project = _owner(request.user, project_id)
        serializer = VerifySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        reference = serializer.validated_data["reference"]
        record = BillingRecord.objects.filter(
            subscription=project.subscription,
            provider=BillingRecord.Provider.DIRECT,
            external_id=reference,
        ).first()
        if record is None:
            return Response(
                {"detail": "Payment reference does not belong to this project."},
                status=status.HTTP_404_NOT_FOUND,
            )
        if record.status == BillingRecord.Status.SUCCEEDED:
            return Response({"status": "already"})
        if record.status in (BillingRecord.Status.REFUNDED, BillingRecord.Status.ABANDONED):
            return Response({"status": record.status})
        if record.provider_status in ("failed", "abandoned"):
            return Response({"status": record.provider_status})
        lock = f"hookstride:billing:verify:{record.pk}"
        if not cache.add(lock, 1, timeout=15):
            return Response({"status": "unverified"})
        try:
            result = _reconcile_verified_payment(reference)
        except ValueError:
            cache.delete(lock)
            return Response(
                {"detail": "Payment verification unavailable."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        return Response({"status": result})
