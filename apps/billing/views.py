"""First-party Paystack checkout and signed, idempotent payment reconciliation.

Three published plans are Free, Team, and prepaid usage-based Flex.
Prices, credits, and quotas always come from trusted server configuration.
"""

import json
import logging
import os
import secrets
from urllib.parse import quote, urlsplit

import httpx
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.db import transaction
from django.http import HttpResponse, HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST
from rest_framework.exceptions import ValidationError

from apps.billing.commercial_offers import (
    commercial_charge_anchor,
    is_commercial_reference,
    validate_settlement_authority,
)
from apps.billing.go_escrow_balances import outstanding_flex_credits
from apps.billing.purchase_terms import (
    EVENT_PLAN_INTENT_PREFIX,
    is_billing_provider_reference,
    record_plan,
)
from apps.billing.renewal import (
    PREFIX,
    apply_verified_consent,
    checkout_integration_identity,
    clear_renewal,
    note_absent_checkout,
    note_unissued_checkout,
    payment_intent_integration_matches,
    reserve_checkout,
)
from apps.billing.signatures import verify_paystack_signature
from apps.billing.team_periods import TEAM_DURATION, period_bounds, period_used
from apps.billing.workspace_entitlements import lock_workspace
from apps.controlplane.models import (
    AccountMembership,
    BillingRecord,
    ProjectSubscription,
)
from apps.security.mfa import has_mfa
from apps.security.passwordless import require_secure_transport
from apps.webhooks.models import Project
from config.billing_catalog import catalog_defaults, preserves_staging_legacy_settlement

logger = logging.getLogger(__name__)


def usd_checkout_scope():
    return preserves_staging_legacy_settlement(
        allowed_hosts=settings.ALLOWED_HOSTS,
        frontend_origin=settings.HOOKSTRIDE_FRONTEND_ORIGIN,
        paystack_key=settings.PAYSTACK_SECRET_KEY,
        override=bool(os.getenv("BILLING_PLANS_JSON", "").strip()),
    )


def _plan_catalog(*, legacy_defaults=False):
    try:
        override = os.getenv("BILLING_PLANS_JSON", "").strip()
        if legacy_defaults and override:
            raise ValueError("Legacy default settlement is unavailable with a catalog override.")
        defaults = catalog_defaults()[1] if legacy_defaults else settings.HOOKSTRIDE_DIRECT_PLANS
        plans = json.loads(override) if override else defaults
    except json.JSONDecodeError:
        raise ValueError("Invalid billing plan configuration.") from None
    if not isinstance(plans, dict):
        raise ValueError("Invalid billing plan configuration.")
    catalog = {}
    for code, details in plans.items():
        if not isinstance(code, str) or not 1 <= len(code) <= 80:
            raise ValueError("Invalid billing plan code.")
        if code == "notification_credits":
            raise ValueError("Notification credit packs are not subscription plans.")
        if not isinstance(details, dict):
            raise ValueError("Invalid billing plan entry.")
        amount = details.get("amount_minor")
        quota = details.get("monthly_event_quota")
        currency = details.get("currency", "GHS")
        if (
            type(amount) is not int
            or amount < 100
            or (quota is not None and (type(quota) is not int or quota < 1))
            or not isinstance(currency, str)
            or len(currency) != 3
        ):
            raise ValueError("Invalid billing plan entry.")
        kind = details.get("billing_kind", "period")
        credits = details.get("credits_per_purchase", 0)
        if kind not in ("period", "credits") or (
            kind == "credits" and (type(credits) is not int or credits < 1)
        ):
            raise ValueError("Invalid billing plan configuration.")
        catalog[code] = {
            "amount_minor": amount,
            "amount_major": amount / 100,
            "monthly_event_quota": quota,
            "currency": currency.upper(),
            "billing_kind": kind,
            "credits_per_purchase": credits,
            "description": details.get("description", ""),
        }
    return catalog


def _project_for_owner(user, project_id):
    return get_object_or_404(
        Project.objects.select_related("subscription", "account"),
        pk=project_id,
        is_active=True,
        account__is_active=True,
        account__memberships__user=user,
        account__memberships__is_active=True,
        account__memberships__role=AccountMembership.Role.OWNER,
    )


class PaystackReferenceNotFound(ValueError):
    """Explicit missing-reference response, not a terminal payment status."""


def _paystack(path, *, payload=None):
    secret = settings.PAYSTACK_SECRET_KEY
    if not secret:
        raise ValueError("Paystack has not been configured.")
    headers = {"Authorization": f"Bearer {secret}", "Content-Type": "application/json"}
    try:
        if payload is None:
            result = httpx.get(
                "https://api.paystack.co" + path, headers=headers, timeout=12
            )
        else:
            result = httpx.post(
                "https://api.paystack.co" + path,
                headers=headers,
                json=payload,
                timeout=12,
            )
        result.raise_for_status()
        reply = result.json()
        if reply.get("status") is not True:
            raise ValueError("Paystack request was not accepted.")
        return reply["data"]
    except httpx.HTTPStatusError as exc:
        if (
            payload is None
            and path.startswith("/transaction/verify/")
            and exc.response.status_code in (400, 404)
        ):
            try:
                reply = exc.response.json()
            except ValueError:
                reply = None
            if (
                isinstance(reply, dict)
                and reply.get("status") is False
                and reply.get("message") in (
                    "Transaction reference not found", "Transaction not found",
                )
            ):
                raise PaystackReferenceNotFound("Payment reference absent.") from None
        # Never record the provider response body or Authorization header.
        logger.warning(
            "Paystack API rejected a billing request (HTTP %s).",
            exc.response.status_code,
        )
        raise ValueError("Payment provider unavailable. Try again later.") from None
    except (httpx.RequestError, KeyError, ValueError, TypeError) as exc:
        logger.warning(
            "Paystack billing request failed (%s), without logging credentials.",
            type(exc).__name__,
        )
        raise ValueError("Payment provider unavailable. Try again later.") from None


@never_cache
@login_required(login_url="console-login")
@require_GET
def billing_page(request, project_id):
    project = _project_for_owner(request.user, project_id)
    # The billing URL identifies the active project explicitly. Keep the
    # dashboard session in sync when navigating here from a bookmarked link.
    from apps.controlplane.dashboard import SELECTED_PROJECT_SESSION_KEY

    if request.session.get(SELECTED_PROJECT_SESSION_KEY) != str(project.pk):
        request.session[SELECTED_PROJECT_SESSION_KEY] = str(project.pk)

    # Paystack redirects with ?reference=... after checkout. Do not trust this
    # redirect as proof of payment: confirm the transaction server-to-server.
    callback_reference = request.GET.get("reference") or request.GET.get("trxref")
    if callback_reference:
        _verify_project_payment(request, project, callback_reference)
        return redirect("console-billing", project_id=project.pk)
    records = BillingRecord.objects.filter(subscription__project=project).order_by(
        "-created_at"
    )[:30]
    from apps.webhooks.usage import get_current_usage

    subscription = project.subscription
    credits = int((subscription.metadata or {}).get("flex_credits", 0))
    return render(
        request,
        "dashboard/billing.html",
        {
            "project": project,
            "free_plan": settings.HOOKSTRIDE_FREE_PLAN,
            "flex_credits": credits if subscription.plan_code == "flex" else 0,
            "usage": get_current_usage(project),
            "membership": AccountMembership.objects.get(
                account=project.account,
                user=request.user,
                is_active=True,
            ),
            "plans": _plan_catalog(),
            "records": records,
            "active_page": "billing",
            "checkout_ready": bool(settings.PAYSTACK_SECRET_KEY.strip()),
            "billing_projects": Project.objects.filter(
                account=project.account, is_active=True
            ).order_by("name"),
        },
    )


@never_cache
@login_required(login_url="console-login")
@require_POST
def paystack_checkout(request, project_id):
    require_secure_transport(request)
    if not has_mfa(request.user):
        return HttpResponseForbidden("Enable MFA before changing billing.")
    project = _project_for_owner(request.user, project_id)
    plan_code = request.POST.get("plan_code", "")
    if plan_code in ("flex", "team") and usd_checkout_scope():
        return HttpResponseForbidden("Request a current USD quote from Billing.")
    plan = _plan_catalog().get(plan_code)
    if not plan:
        return HttpResponseForbidden("Plan not available.")
    if project.subscription.provider not in (
        ProjectSubscription.Provider.DIRECT,
        ProjectSubscription.Provider.MANUAL,
    ):
        return HttpResponseForbidden("Switch billing provider before checkout.")
    if (
        project.subscription.plan_code == "flex"
        and plan_code != "flex"
        and int((project.subscription.metadata or {}).get("flex_credits", 0)) > 0
    ):
        return HttpResponseForbidden(
            "Use remaining Flex credits before switching to a period plan."
        )
    if (
        project.subscription.status == ProjectSubscription.Status.ACTIVE
        and project.subscription.current_period_end
        and project.subscription.current_period_end > timezone.now()
        and project.subscription.plan_code != plan_code
    ):
        return HttpResponseForbidden(
            "Plan changes are available at the end of the current prepaid period."
        )
    if not settings.PAYSTACK_SECRET_KEY.strip():
        logger.error("Checkout configuration missing: PAYSTACK_SECRET_KEY is not set.")
        messages.error(
            request,
            "Paid checkout is temporarily unavailable. The payment integration "
            "has not been configured. Please contact support.",
        )
        return redirect("console-billing", project_id=project.pk)

    reference = "whr_" + secrets.token_hex(16)
    identity = checkout_integration_identity()
    try:
        reserve_checkout(
            project, request.user, reference=reference, plan_code=plan_code, plan=plan,
        )
    except ValidationError as exc:
        return HttpResponseForbidden(str(exc.detail[0]))
    try:
        data = _paystack(
            "/transaction/initialize",
            payload={
                "email": request.user.email,
                "amount": str(plan["amount_minor"]),
                "currency": plan["currency"],
                "reference": reference,
                "callback_url": request.build_absolute_uri(
                    f"/app/projects/{project.pk}/billing/"
                ),
            },
        )
        url = data["authorization_url"]
        hostname = urlsplit(url).hostname or ""
        if urlsplit(url).scheme != "https" or not (
            hostname == "paystack.com" or hostname.endswith(".paystack.com")
        ):
            logger.error("Paystack returned an invalid checkout destination.")
            raise ValueError("Unexpected checkout destination.")
    except (ValueError, KeyError, TypeError):
        note_unissued_checkout(reference, identity)
        # A transport error does not establish a provider-side failure.
        # Keep the reserved reference available for read-only reconciliation.
        messages.error(
            request,
            "We couldn't start the Paystack checkout. No paid plan was activated. "
            "Please try again or contact support if the problem continues.",
        )
        return redirect("console-billing", project_id=project.pk)
    return redirect(url)


def _settlement_plan(record):
    plan = record_plan(record, _plan_catalog)
    if (
        plan is not None
        or record.reserved_plan is not None
        or record.purchase_terms is not None
        or not settings.HOOKSTRIDE_BILLING_DEV_SANDBOX_CATALOG
        or not preserves_staging_legacy_settlement(
            allowed_hosts=settings.ALLOWED_HOSTS,
            frontend_origin=settings.HOOKSTRIDE_FRONTEND_ORIGIN,
            paystack_key=settings.PAYSTACK_SECRET_KEY,
            override=bool(os.getenv("BILLING_PLANS_JSON", "").strip()),
        )
    ):
        return plan
    # Only the settlement path can use this fallback, after a matching provider
    # success. Never reinterpret a snapshot or feed these terms to new offers.
    return _plan_catalog(legacy_defaults=True).get(record.plan_code)


def _reconcile_verified_payment(reference):
    """Verify a Paystack reference and settle it at most once per charge.

    The provider check is deliberately outside the DB transaction. The row
    locks make a callback, manual verification and webhook safe to race.
    """
    from apps.billing.custom_checkout import anchor as custom_charge_anchor
    from apps.billing.custom_checkout import settle_custom_payment
    from apps.billing.event_plan_authority import (
        event_plan_anchor,
        event_plan_legacy_purchase_allowed,
        settle_event_plan_payment,
    )

    record = (
        BillingRecord.objects.filter(
            provider=BillingRecord.Provider.DIRECT, external_id=reference
        )
        .only("status")
        .first()
    )
    if record is None:
        return "unknown"
    if record.status == BillingRecord.Status.SUCCEEDED:
        return "already"
    if record.status == BillingRecord.Status.REFUNDED:
        return "conflict"

    identity = checkout_integration_identity()
    if not payment_intent_integration_matches(reference, record.pk, identity):
        return "conflict"
    if is_commercial_reference(reference) and commercial_charge_anchor(record) is None:
        return "conflict"
    if record.plan_code == "custom" and custom_charge_anchor(record) is None:
        return "conflict"
    if reference.startswith(EVENT_PLAN_INTENT_PREFIX) and event_plan_anchor(record) is None:
        return "conflict"
    try:
        payment = _paystack(f"/transaction/verify/{quote(reference, safe='')}")
    except PaystackReferenceNotFound:
        note_absent_checkout(reference, identity)
        return "unverified"
    with transaction.atomic():
        record = (
            BillingRecord.objects.select_for_update()
            .filter(provider=BillingRecord.Provider.DIRECT, external_id=reference)
            .first()
        )
        if record is None:
            return "unknown"
        if record.status == BillingRecord.Status.SUCCEEDED:
            return "already"
        if record.status == BillingRecord.Status.REFUNDED:
            return "conflict"
        if not payment_intent_integration_matches(reference, record.pk, identity):
            return "conflict"
        if is_commercial_reference(reference) and commercial_charge_anchor(record) is None:
            return "conflict"
        if record.plan_code == "custom" and custom_charge_anchor(record) is None:
            return "conflict"
        if reference.startswith(EVENT_PLAN_INTENT_PREFIX) and event_plan_anchor(record) is None:
            return "conflict"
        if not isinstance(payment, dict):
            return "mismatch"
        from apps.billing.payment_sandbox_evidence import payment_domain_matches

        versioned_quote = (
            event_plan_anchor(record) if reference.startswith(EVENT_PLAN_INTENT_PREFIX)
            else custom_charge_anchor(record) if record.plan_code == "custom" else None
        )
        if versioned_quote is not None and not payment_domain_matches(
            versioned_quote.policy,payment,
        ):
            return "mismatch"
        # Validate all provider responses before changing *any* local status.
        # A callback or browser navigation is never proof of payment.
        if not (
            payment.get("reference") == reference
            and type(payment.get("amount")) is int
            and payment["amount"] == record.amount_minor
            and payment.get("currency") == record.currency
        ):
            logger.warning(
                "Paystack verification details do not match the recorded charge."
            )
            return "mismatch"
        if record.checkout_absent_at is not None:
            lock_workspace(record.subscription.project.account_id)
            record.checkout_absent_at = None
            record.save(update_fields=["checkout_absent_at"])
        provider_status = payment.get("status")
        if provider_status in ("success", "abandoned", "failed", "pending",
                               "ongoing", "processing", "queued"):
            if (record.provider_status in ("failed", "abandoned")
                    and provider_status in ("pending", "ongoing", "processing", "queued")):
                return record.provider_status
            record.provider_status = provider_status
            if (
                record.status in (BillingRecord.Status.UNVERIFIED, BillingRecord.Status.FAILED)
                and provider_status in ("pending", "ongoing", "processing", "queued")
            ):
                # Historical local initialization errors are not provider failures.
                # Restore the unresolved fence and keep the reference in the sweep.
                lock_workspace(record.subscription.project.account_id)
                record.status = BillingRecord.Status.PENDING
                record.save(update_fields=["provider_status", "status"])
            elif provider_status == "success" and record.status != BillingRecord.Status.UNVERIFIED:
                # A verified charge is not settled until the entitlement checks pass.
                lock_workspace(record.subscription.project.account_id)
                record.status = BillingRecord.Status.UNVERIFIED
                record.save(update_fields=["provider_status", "status"])
            else:
                record.save(update_fields=["provider_status"])
        if provider_status in ("abandoned", "failed"):
            local_status = (
                BillingRecord.Status.ABANDONED
                if provider_status == "abandoned"
                else BillingRecord.Status.FAILED
            )
            if record.status != local_status:
                record.status = local_status
                record.save(update_fields=["status"])
            lock_workspace(record.subscription.project.account_id)
            subscription = ProjectSubscription.objects.select_for_update().get(
                pk=record.subscription_id,
            )
            if reference.startswith(PREFIX):
                clear_renewal(subscription)
                subscription.save(update_fields=["metadata", "updated_at"])
            elif (subscription.metadata or {}).get("renewal_reference") == reference:
                metadata = dict(subscription.metadata)
                metadata.pop("renewal_reference", None)
                metadata.pop("renewal_consent", None)
                subscription.metadata = metadata
                subscription.save(update_fields=["metadata", "updated_at"])
            return provider_status
        if provider_status != "success":
            # Only Paystack may establish a pending transaction.
            return "unpaid" if provider_status in (
                "pending", "ongoing", "processing", "queued",
            ) else "unverified"
        # New commercial records need an exact one-time quote-consent anchor
        # and a trusted in-window provider payment before granting anything.
        if is_commercial_reference(reference) and not validate_settlement_authority(
            record, payment,
        ):
            return "conflict"
        if reference.startswith(EVENT_PLAN_INTENT_PREFIX):
            return settle_event_plan_payment(record, payment)
        if record.plan_code == "custom":
            return settle_custom_payment(record, payment)
        from apps.alerts.credits import PLAN_CODE, settle_credit_pack
        if record.plan_code == PLAN_CODE:
            lock_workspace(record.subscription.project.account_id)
            return settle_credit_pack(record)
        plan = _settlement_plan(record)
        if not plan or (
            record.amount_minor != plan["amount_minor"]
            or record.currency != plan["currency"]
        ):
            logger.error("Billing plan catalog no longer matches the charge.")
            return "mismatch"

        lock_workspace(record.subscription.project.account_id)
        from apps.billing.custom_periods import legacy_event_purchase_allowed

        if (
            not legacy_event_purchase_allowed(record.subscription.project.account_id)
            or not event_plan_legacy_purchase_allowed(record.subscription.project.account_id)
        ):
            return "conflict"
        subscription = ProjectSubscription.objects.select_for_update().get(
            pk=record.subscription_id
        )
        if subscription.provider not in (
            ProjectSubscription.Provider.DIRECT,
            ProjectSubscription.Provider.MANUAL,
        ):
            logger.error(
                "A verified direct charge conflicts with the billing provider."
            )
            return "conflict"
        if (
            subscription.status == ProjectSubscription.Status.ACTIVE
            and subscription.current_period_end
            and subscription.current_period_end > timezone.now()
            and subscription.plan_code != record.plan_code
        ):
            logger.error(
                "Verified charge conflicts with active prepaid plan; review refund."
            )
            return "conflict"
        if (
            subscription.plan_code == "flex" and record.plan_code != "flex"
            and outstanding_flex_credits(subscription.pk)
        ):
            logger.error("Verified plan switch conflicts with reserved Flex credits.")
            return "conflict"
        now = timezone.now()
        previous_team = subscription.plan_code == "team"
        previous_end = subscription.current_period_end
        if (
            previous_team and record.plan_code == "team"
            and previous_end and previous_end > now
            and subscription.project.monthly_event_quota != plan["monthly_event_quota"]
        ):
            logger.error("Verified Team charge conflicts with an active purchased allowance.")
            return "conflict"
        bounds = period_bounds(subscription, now) if previous_team else None
        legacy_active = (
            previous_team and previous_end is not None and previous_end > now and bounds is None
        )
        subscription.provider = ProjectSubscription.Provider.DIRECT
        subscription.plan_code = record.plan_code
        subscription.status = ProjectSubscription.Status.ACTIVE
        if plan.get("billing_kind") == "credits":
            metadata = dict(subscription.metadata or {})
            metadata.pop("team_period_start", None)
            metadata.pop("team_period_used", None)
            metadata.pop("team_calendar_from", None)
            metadata.pop("team_purchased_quota", None)
            metadata["flex_credits"] = (
                int(metadata.get("flex_credits", 0)) + plan["credits_per_purchase"]
            )
            subscription.metadata = metadata
            subscription.current_period_end = None
            subscription.save(
                update_fields=[
                    "provider",
                    "plan_code",
                    "status",
                    "current_period_end",
                    "metadata",
                ]
            )
        else:
            metadata = dict(subscription.metadata or {})
            # A late legacy payment extends access under its reserved terms.
            # Never replace already purchased paid-period windows mid-period.
            if bounds:
                start, _ = bounds
                metadata["team_period_used"] = period_used(subscription, start)
                metadata["team_period_start"] = start.isoformat()
                if record.team_allowance_window == "calendar_month":
                    metadata.setdefault("team_calendar_from", previous_end.isoformat())
            elif not legacy_active and record.team_allowance_window == "prepaid_period":
                metadata.pop("team_calendar_from", None)
                metadata["team_period_used"] = 0
                metadata["team_period_start"] = now.isoformat()
            else:
                metadata.pop("team_period_used", None)
                metadata.pop("team_period_start", None)
                metadata.pop("team_calendar_from", None)
            metadata["team_purchased_quota"] = plan["monthly_event_quota"]
            start = max(now, subscription.current_period_end or now)
            subscription.current_period_end = start + TEAM_DURATION
            subscription.metadata = metadata
            subscription.save(
                update_fields=["provider", "plan_code", "status", "current_period_end", "metadata"]
            )

        apply_verified_consent(subscription, record, payment, plan)
        subscription.save(update_fields=["metadata", "updated_at"])

        project = subscription.project
        project.monthly_event_quota = plan["monthly_event_quota"]
        project.save(update_fields=["monthly_event_quota"])
        record.status = BillingRecord.Status.SUCCEEDED
        record.credits_granted = (
            plan["credits_per_purchase"] if plan.get("billing_kind") == "credits" else None
        )
        record.occurred_at = timezone.now()
        record.save(update_fields=["status", "credits_granted", "occurred_at"])
    return "succeeded"


def _verify_project_payment(request, project, reference):
    """Reconcile only a charge belonging to the authenticated owner's project."""
    record = BillingRecord.objects.filter(
        subscription=project.subscription,
        provider=BillingRecord.Provider.DIRECT,
        external_id=reference,
    ).first()
    if record is None:
        messages.error(request, "Payment reference not found in this project.")
        return
    if record.status == BillingRecord.Status.SUCCEEDED:
        messages.info(request, "This payment has already been applied.")
        return

    # Avoid repeated verify API calls from reloads or concurrent clicks.
    cache_key = f"hookstride:billing:verify:{record.pk}"
    if not cache.add(cache_key, 1, timeout=15):
        messages.info(
            request, "Verification is already in progress. It will update automatically."
        )
        return
    try:
        result = _reconcile_verified_payment(reference)
    except ValueError:
        cache.delete(cache_key)
        messages.error(
            request, "Paystack verification is unavailable. We will check again automatically."
        )
        return

    if result in ("succeeded", "already"):
        messages.success(request, "Payment verified. Your billing plan is now updated.")
    elif result == "unpaid":
        messages.warning(
            request,
            "Paystack has not confirmed this transaction yet. We will check again automatically.",
        )
    elif result == "abandoned":
        messages.info(request, "Checkout was abandoned. No plan or credits were added.")
    elif result == "failed":
        messages.warning(request, "Paystack reports that this payment failed.")
    elif result == "conflict":
        messages.error(
            request,
            "Payment verified but conflicts with your current plan. Contact billing support.",
        )
    else:
        messages.error(
            request,
            "Payment details did not match this charge. Contact billing support.",
        )


@never_cache
@login_required(login_url="console-login")
@require_POST
def paystack_verify_payment(request, project_id):
    require_secure_transport(request)
    if not has_mfa(request.user):
        return HttpResponseForbidden("Enable MFA before verifying billing.")
    project = _project_for_owner(request.user, project_id)
    _verify_project_payment(request, project, request.POST.get("reference", ""))
    return redirect("console-billing", project_id=project.pk)


@csrf_exempt
@require_POST
def paystack_webhook(request):
    # Always authenticate the exact raw request body before JSON parsing.
    if not verify_paystack_signature(
        request.body,
        request.headers,
        webhook_secret=settings.PAYSTACK_WEBHOOK_SECRET,
        legacy_secret=settings.PAYSTACK_SECRET_KEY,
    ):
        return HttpResponse(status=401)
    try:
        body = json.loads(request.body)
        if not isinstance(body, dict):
            return HttpResponse(status=400)
        event_type = body.get("event")
        if event_type == "charge.success":
            reference = body["data"]["reference"]
            if not (is_billing_provider_reference(reference) or is_commercial_reference(reference)):
                return JsonResponse({"ok": True})
        elif event_type in (
            "refund.pending", "refund.processing", "refund.needs-attention",
            "refund.failed", "refund.processed",
        ):
            refund_data = body["data"]
            if not isinstance(refund_data, dict):
                return HttpResponse(status=400)
            reference = refund_data.get("transaction_reference")
            amount = refund_data.get("amount")
            currency = refund_data.get("currency")
            refund_reference = refund_data.get("refund_reference") or ""
            if not (is_billing_provider_reference(reference) or is_commercial_reference(reference)):
                return JsonResponse({"ok": True})
            if (
                not isinstance(amount, (str, int))
                or isinstance(amount, bool)
                or not isinstance(currency, str)
                or len(currency) != 3
                or not isinstance(refund_reference, str)
                or len(refund_reference) > 100
            ):
                return HttpResponse(status=400)
            from apps.billing.tasks import process_paystack_refund

            try:
                process_paystack_refund.delay(reference, refund_reference, amount, currency)
            except Exception:
                # Never acknowledge accepted work if Redis cannot queue it.
                logger.error("Unable to queue Paystack refund reconciliation.")
                return HttpResponse(status=503)
            return JsonResponse({"ok": True})
        else:
            # Includes signed Paystack ping events and events not subscribed to billing.
            return JsonResponse({"ok": True})
    except (KeyError, TypeError, ValueError, json.JSONDecodeError):
        return HttpResponse(status=400)
    try:
        result = _reconcile_verified_payment(reference)
    except ValueError:
        return HttpResponse(status=503)
    if result in ("unknown", "already", "succeeded"):
        return JsonResponse({"ok": True})
    if result == "unpaid":
        return HttpResponse(status=503)
    if result == "conflict":
        # A late charge webhook must not retry forever after a verified refund.
        if BillingRecord.objects.filter(
            provider=BillingRecord.Provider.DIRECT,
            external_id=reference,
            status=BillingRecord.Status.REFUNDED,
        ).exists():
            return JsonResponse({"ok": True})
        return HttpResponse(status=409)
    return HttpResponse(status=400)
