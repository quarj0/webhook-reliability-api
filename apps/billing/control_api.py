"""Owner-only, project-isolated payment and subscription Control API."""

import os
import secrets
from urllib.parse import urlsplit

from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response

from apps.alerts.channels import available_channels
from apps.alerts.credits import PLAN_CODE, credit_offer, credit_snapshot
from apps.alerts.entitlements import paid_alert_plan
from apps.alerts.models import NotificationCreditPack
from apps.billing.go_escrow_balances import outstanding_flex_credits
from apps.billing.plan_policy import (
    UNLIMITED_CONNECTION_RESOURCES,
    active_project_limits,
    commercial_features,
    polling_consumer_group_limit,
)
from apps.billing.purchase_terms import (
    FLEX_MAX_BUNDLES_PER_CHECKOUT,
    flex_bundle_limit,
    flex_purchase_terms,
)
from apps.billing.renewal import (
    cancel_renewal,
    cancel_workspace_team_renewal,
    checkout_integration_identity,
    note_unissued_checkout,
    pending_renewal,
    renewal_available,
    reserve_checkout,
    workspace_team_change,
)
from apps.billing.views import (
    _paystack,
    _plan_catalog,
    _reconcile_verified_payment,
    usd_checkout_scope,
)
from apps.billing.workspace_downgrade import (
    lock_workspace_renewal_owner,
    workspace_downgrade_state,
)
from apps.billing.workspace_entitlements import (
    commercial_plan,
    flex_credits,
    lock_workspace,
    require_plan_feature,
    standard_history_days,
    workspace_plan_features,
)
from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.controlplane.models import (
    AccountMembership,
    BillingRecord,
    BillingRefund,
    ProjectSubscription,
    WorkspaceAuditEvent,
)
from apps.events.delivery_plane import DjangoDeliveryDisabled, require_django_delivery
from apps.ingress.route_conditions import legacy_advanced_route_plan_available
from apps.webhooks.allowances import usage_snapshot
from apps.webhooks.models import Project
from config.billing_catalog import staging_catalog_preview


def _resource_limits_catalog():
    """Use the enforcement modules themselves; absent branches report unknown."""
    from importlib import import_module

    plans = ("free", "team", "flex")
    catalog = {plan: {"active_projects": limit} for plan, limit in active_project_limits().items()}
    readers = (
        ("active_api_keys", "resource_limits", "_api_key_limits", ()),
        ("active_destinations", "destination_capacity", "_limits", ()),
        ("active_sources", "ingress_capacity", "_limits", ("source",)),
        ("active_routes", "ingress_capacity", "_limits", ("route",)),
        ("reference_bindings", "reference_capacity", "_limits", ("reference_binding",)),
        ("registration_keys", "reference_capacity", "_limits", ("registration_key",)),
    )
    for name, module, reader, args in readers:
        full_name = f"apps.billing.{module}"
        try:
            limits = getattr(import_module(full_name), reader)(*args)
        except ModuleNotFoundError as exc:
            if exc.name != full_name:
                raise
            limits = {}
        for plan in plans:
            catalog[plan][name] = limits.get(plan)
    return catalog


class CheckoutSerializer(serializers.Serializer):
    plan_code = serializers.CharField(max_length=80)
    auto_renew = serializers.BooleanField(default=False)
    expected_plan_amount_minor = serializers.IntegerField(min_value=0, required=False)
    expected_plan_currency = serializers.CharField(min_length=3, max_length=3, required=False)
    flex_bundles = serializers.IntegerField(
        min_value=1, max_value=FLEX_MAX_BUNDLES_PER_CHECKOUT, required=False,
    )
    expected_flex_credits = serializers.IntegerField(min_value=1, required=False)
    expected_quantity = serializers.IntegerField(min_value=1, required=False)
    expected_amount_minor = serializers.IntegerField(min_value=100, required=False)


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


def _workspace_plan_access(project, notification_credits):
    features = workspace_plan_features(project.account_id)
    if features is None:
        return None
    channels = available_channels(project)
    try:
        require_django_delivery(project.pk)
        django_delivery = True
    except DjangoDeliveryDisabled:
        django_delivery = False
    fleet = (
        bool(project.django_admission_epoch)
        and project.environment == Project.Environment.PRODUCTION
    )
    delivery = django_delivery or fleet
    ingress = delivery and settings.WEBHOOK_INGRESS_ENABLED
    available = {
        "advanced_routing": ingress and legacy_advanced_route_plan_available(project.account_id),
        "payload_transformations": ingress,
        "slack_alerts": "slack" in channels,
        "paid_notification_credits": notification_credits["offer"] is not None,
        "custom_webhook_alerts": "webhook" in channels,
        "bulk_replay": delivery,
        "advanced_recovery": fleet,
        "advanced_analytics": delivery,
    }
    features["available"] = {
        name: included and available[name] for name, included in features["included"].items()
    }
    return features


class BillingOverviewView(ControlPlaneAuthenticatedView):
    @extend_schema(responses={200: dict, 503: dict})
    def get(self, request, project_id):
        project = _owner(request.user, project_id)
        subscription = project.subscription
        # A billing history read never contacts the payment provider.
        # New checkouts are confirmed through their return flow or webhook.
        records = BillingRecord.objects.filter(
            subscription=subscription,
        ).select_related("usdcheckoutquote").order_by("-created_at")[:50]
        refunds = BillingRefund.objects.filter(
            billing_record__subscription=subscription,
        ).select_related("billing_record").order_by("-updated_at")[:50]
        allowance = usage_snapshot(project)
        if allowance.get("schema_version") == 2:
            # Do not present legacy payment offers, renewal dates, or quota
            # as the currently purchased versioned authority. Historical
            # records remain readable through the same owner scope.
            verified = allowance["versioned_balance"]
            return Response({
                "schema_version": 2,
                "billing_authority": "versioned",
                "legacy_checkout_available": False,
                "workspace_allowance": allowance,
                "commercial_plan": verified["plan"],
                "subscription": None,
                "workspace_team_change": None,
                "workspace_downgrade": None,
                "plans": {},
                "notification_credits": credit_snapshot(project.account_id),
                "records": [
                    {
                        "reference": record.external_id,
                        "plan_code": record.plan_code,
                        "amount_minor": record.amount_minor,
                        "currency": record.currency,
                        "status": record.customer_status,
                        "created_at": record.created_at,
                        **({
                            "list_amount_minor": record.usdcheckoutquote.list_amount_minor,
                            "list_currency": "USD",
                        } if hasattr(record, "usdcheckoutquote") else {}),
                    }
                    for record in records
                ],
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
            }, status=200 if verified["available"] else 503,
                headers={"Cache-Control": "private, no-store"})
        notification_credits = credit_snapshot(project.account_id)
        plans = _plan_catalog()
        free_quota = settings.CONTROL_DEFAULT_EVENT_QUOTA
        preview = staging_catalog_preview(
            allowed_hosts=settings.ALLOWED_HOSTS,
            frontend_origin=settings.HOOKSTRIDE_FRONTEND_ORIGIN,
            paystack_key=settings.PAYSTACK_SECRET_KEY,
            override=bool(os.getenv("BILLING_PLANS_JSON", "").strip()),
            revised=settings.HOOKSTRIDE_BILLING_DEV_SANDBOX_CATALOG,
        )
        team_change = workspace_team_change(project.account_id)
        current_plan = commercial_plan(project.account_id)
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
                "workspace_allowance": allowance,
                "workspace_plan_features": _workspace_plan_access(project, notification_credits),
                "workspace_team_change": team_change,
                "workspace_downgrade": workspace_downgrade_state(
                    project.account_id, team=team_change, plan=current_plan,
                ),
                "notification_credits": notification_credits,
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
                "plans": plans,
                # The catalog's standard Free offer is independent of the
                # current workspace plan, historical quota, or usage balance.
                "free_monthly_event_quota": (
                    free_quota if type(free_quota) is int and free_quota > 0 else None
                ),
                **({"staging_catalog_preview": preview} if preview is not None else {}),
                "flex_max_bundles_per_checkout": flex_bundle_limit(plans.get("flex")),
                "resource_limits": _resource_limits_catalog(),
                "resource_limits_unlimited": sorted(UNLIMITED_CONNECTION_RESOURCES),
                "plan_quote_verification": True,
                "commercial_plan": current_plan,
                "plan_limits": {
                    plan: {
                        "retention_days": days,
                        "polling_groups": polling_consumer_group_limit(plan),
                    }
                    for plan, days in standard_history_days().items()
                },
                "plan_feature_catalog": {
                    plan: commercial_features(plan) for plan in ("free", "flex", "team", "custom")
                },
                "records": [
                    {
                        "reference": record.external_id,
                        "plan_code": record.plan_code,
                        "amount_minor": record.amount_minor,
                        "currency": record.currency,
                        "status": record.customer_status,
                        "created_at": record.created_at,
                        **({
                            "list_amount_minor": record.usdcheckoutquote.list_amount_minor,
                            "list_currency": "USD",
                        } if hasattr(record, "usdcheckoutquote") else {}),
                    }
                    for record in records
                ],
            }
        )


class BillingCheckoutView(ControlPlaneAuthenticatedView):
    require_flex_bundles = False

    @extend_schema(request=CheckoutSerializer, responses={201: dict})
    def post(self, request, project_id):
        project = _owner(request.user, project_id)
        serializer = CheckoutSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        quote = serializer.validated_data
        code = quote["plan_code"]
        bundles = quote.get("flex_bundles")
        expected_credits = quote.get("expected_flex_credits")
        if self.require_flex_bundles:
            required = {"expected_plan_amount_minor", "expected_plan_currency"}
            if (
                code != "flex" or bundles is None or expected_credits is None
                or not required <= quote.keys()
            ):
                raise ValidationError({
                    "detail": "Flex bundle checkout requires the complete displayed quote.",
                })
        elif bundles is not None or expected_credits is not None:
            raise ValidationError({"detail": "Use the Flex bundle checkout for bundle quantities."})
        if code == PLAN_CODE:
            if "expected_plan_amount_minor" in quote or "expected_plan_currency" in quote:
                raise ValidationError({"detail": "Unexpected subscription quote."})
            return self._notification_checkout(request, project, serializer.validated_data)
        if (
            "expected_quantity" in serializer.validated_data
            or "expected_amount_minor" in serializer.validated_data
        ):
            raise ValidationError({"detail": "Unexpected notification pack quote."})
        if code in ("flex", "team") and usd_checkout_scope():
            return Response({"detail": "Request a current USD checkout quote."}, status=409)
        plan = _plan_catalog().get(code)
        if not plan:
            raise ValidationError({"plan_code": "Unknown plan."})
        if self.require_flex_bundles:
            plan = flex_purchase_terms(plan, bundles)
            if not plan or expected_credits != plan["credits_per_purchase"]:
                return Response(
                    {"detail": "Flex quote changed. Refresh billing before purchasing."},
                    status=status.HTTP_409_CONFLICT,
                )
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


    def _notification_checkout(self, request, project, data):
        if not paid_alert_plan(project.account_id):
            raise PermissionDenied({"detail": "Notification credits require a paid workspace."})
        offer = credit_offer()
        origin = settings.HOOKSTRIDE_FRONTEND_ORIGIN.rstrip("/")
        if data["auto_renew"]:
            raise ValidationError({"detail": "Notification packs are one-time purchases."})
        if not offer or urlsplit(origin).scheme != "https" or not urlsplit(origin).hostname:
            return Response({"detail": "Notification credit checkout unavailable."}, status=503)
        if (
            data.get("expected_quantity") != offer["quantity"]
            or data.get("expected_amount_minor") != offer["amount_minor"]
        ):
            return Response({
                "detail": "Notification pack quote changed. Refresh billing before checkout.",
            }, status=409)
        reference = "whr_alert_" + secrets.token_hex(16)
        identity = checkout_integration_identity()
        with transaction.atomic():
            lock_workspace(project.account_id)
            require_plan_feature(project, "paid_notification_credits")
            if not paid_alert_plan(project.account_id):
                raise PermissionDenied({"detail": "Notification credits require a paid workspace."})
            subscription = ProjectSubscription.objects.select_for_update().get(project=project)
            if settings.HOOKSTRIDE_BILLING_RESERVATIONS_PAUSED:
                return Response(
                    {"detail": "New purchases are temporarily unavailable."}, status=503,
                )
            record = BillingRecord.objects.create(
                subscription=subscription, provider=BillingRecord.Provider.DIRECT,
                external_id=reference, plan_code=PLAN_CODE,
                amount_minor=offer["amount_minor"], currency=offer["currency"],
                status=BillingRecord.Status.UNVERIFIED, occurred_at=timezone.now(),
            )
            NotificationCreditPack.objects.create(
                record=record, quantity=offer["quantity"],
                provider_key_fingerprint=identity,
            )
        try:
            reply = _paystack("/transaction/initialize", payload={
                "email": request.user.email, "amount": str(record.amount_minor),
                "currency": record.currency, "reference": reference,
                "callback_url": f"{origin}/dashboard/projects/{project.pk}/billing",
            })
            url = reply["authorization_url"]
            parsed = urlsplit(url)
            if parsed.scheme != "https" or not parsed.hostname or not (
                parsed.hostname == "paystack.com" or parsed.hostname.endswith(".paystack.com")
            ) or parsed.username or parsed.password:
                raise ValueError("Invalid payment destination.")
        except (KeyError, ValueError, TypeError):
            # The request may have reached Paystack. Never manufacture a failed
            # or pending provider status; the existing reconciliation sweep verifies it.
            note_unissued_checkout(reference, identity)
            return Response({
                "detail": "Checkout not confirmed. Check billing history before retrying.",
            }, status=503)
        with transaction.atomic():
            current = BillingRecord.objects.select_for_update().get(pk=record.pk)
            if current.status not in (
                BillingRecord.Status.UNVERIFIED, BillingRecord.Status.PENDING,
            ) or current.provider_status == "success":
                return Response({
                    "detail": "Checkout no longer pending. Refresh billing.",
                }, status=409)
            NotificationCreditPack.objects.filter(record=current).update(checkout_issued=True)
        return Response({"authorization_url": url, "reference": reference}, status=201)


class FlexBillingCheckoutView(BillingCheckoutView):
    """Distinct path so older API replicas cannot fall back to a single bundle."""

    require_flex_bundles = True


class BillingRenewalView(ControlPlaneAuthenticatedView):
    @extend_schema(request=None, responses={200: dict})
    def delete(self, request, project_id):
        project = _owner(request.user, project_id)
        cancel_renewal(project)
        return Response({
            "auto_renew": False, "renewal_pending": pending_renewal(project.subscription),
        })


class WorkspaceTeamRenewalView(ControlPlaneAuthenticatedView):
    @extend_schema(request=None, responses={200: dict, 409: dict})
    def delete(self, request, project_id):
        with transaction.atomic():
            project = lock_workspace_renewal_owner(request, project_id)
            from apps.billing.versioned_balance_api import has_versioned_allowance_history

            if has_versioned_allowance_history(project.account_id):
                return Response({
                    "code": "VERSIONED_BILLING_REQUIRED",
                    "detail": "Use the current versioned billing authority.",
                }, status=409)
            return Response(cancel_workspace_team_renewal(project.account_id))


class WorkspaceDowngradeSerializer(serializers.Serializer):
    target_plan = serializers.ChoiceField(choices=["free"])
    expected_paid_until = serializers.DateTimeField()
    confirm = serializers.BooleanField()

    def validate(self, attrs):
        if set(self.initial_data) != {"target_plan", "expected_paid_until", "confirm"}:
            raise serializers.ValidationError("Confirm the exact Free fallback and paid end date.")
        if self.initial_data["confirm"] is not True:
            raise serializers.ValidationError("Explicit downgrade confirmation is required.")
        return attrs


class WorkspaceDowngradeView(ControlPlaneAuthenticatedView):
    @extend_schema(request=WorkspaceDowngradeSerializer, responses={200: dict, 409: dict})
    def post(self, request, project_id):
        serializer = WorkspaceDowngradeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        expected = serializer.validated_data["expected_paid_until"]
        with transaction.atomic():
            project = lock_workspace_renewal_owner(request, project_id)
            from apps.billing.versioned_balance_api import has_versioned_allowance_history

            if has_versioned_allowance_history(project.account_id):
                return Response({
                    "code": "VERSIONED_BILLING_REQUIRED",
                    "detail": "Use the current versioned billing authority.",
                }, status=409)
            before = workspace_downgrade_state(project.account_id)
            if (
                before["state"] not in {"available", "nonrenewing"}
                or before["paid_until"] != expected
            ):
                return Response({
                    "detail": "The workspace billing state changed; refresh before confirming.",
                    "workspace_downgrade": before,
                }, status=409)
            if before["state"] == "available":
                # Existing provider consent and every pending payment record
                # remain historically auditable. Only future renewal authority
                # is removed; do not contact Paystack or edit a paid grant.
                cancel_workspace_team_renewal(project.account_id)
                after = workspace_downgrade_state(project.account_id)
                if after["state"] != "nonrenewing" or after["paid_until"] != expected:
                    raise ValidationError(
                        "The workspace billing state changed; no change was made."
                    )
                WorkspaceAuditEvent.objects.create(
                    account_id=project.account_id, actor=request.user,
                    action="workspace_team_nonrenewal", subject=str(project.pk),
                    metadata={"paid_until": expected.isoformat(), "target_plan": "free"},
                )
            else:
                # A duplicate confirmation cannot create another audit event
                # or imply a new entitlement. The pass was already nonrenewing.
                after = before
            return Response({"workspace_downgrade": after})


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
