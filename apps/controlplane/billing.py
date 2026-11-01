"""First-party Paystack checkout and signed, idempotent payment reconciliation.

Three published plans are Free, Team, and prepaid usage-based Flex.
Prices, credits, and quotas always come from trusted server configuration.
"""

import hashlib
import hmac
import json
import logging
import os
import re
import secrets
from datetime import timedelta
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

from apps.webhooks.models import Project

from .mfa import has_mfa
from .models import AccountMembership, BillingRecord, ProjectSubscription
from .passwordless import require_secure_transport

logger = logging.getLogger(__name__)


def _plan_catalog():
    try:
        override = os.getenv("BILLING_PLANS_JSON", "").strip()
        plans = json.loads(override) if override else settings.HOOKSTRIDE_DIRECT_PLANS
    except json.JSONDecodeError:
        raise ValueError("Invalid billing plan configuration.") from None
    if not isinstance(plans, dict):
        raise ValueError("Invalid billing plan configuration.")
    catalog = {}
    for code, details in plans.items():
        if not isinstance(code, str) or not 1 <= len(code) <= 80:
            raise ValueError("Invalid billing plan code.")
        if not isinstance(details, dict):
            raise ValueError("Invalid billing plan entry.")
        amount = details.get("amount_minor")
        quota = details.get("monthly_event_quota")
        currency = details.get("currency", "GHS")
        if (type(amount) is not int or amount < 100 or
                (quota is not None and (type(quota) is not int or quota < 1)) or
                not isinstance(currency, str) or len(currency) != 3):
            raise ValueError("Invalid billing plan entry.")
        kind = details.get("billing_kind", "period")
        credits = details.get("credits_per_purchase", 0)
        if (
            kind not in ("period", "credits")
            or (kind == "credits" and (type(credits) is not int or credits < 1))
        ):
            raise ValueError("Invalid billing plan configuration.")
        catalog[code] = {
            "amount_minor": amount, "amount_major": amount / 100,
            "monthly_event_quota": quota, "currency": currency.upper(),
            "billing_kind": kind, "credits_per_purchase": credits,
            "description": details.get("description", ""),
        }
    return catalog


def _project_for_owner(user, project_id):
    return get_object_or_404(
        Project.objects.select_related("subscription", "account"),
        pk=project_id, is_active=True, account__is_active=True,
        account__memberships__user=user,
        account__memberships__is_active=True,
        account__memberships__role=AccountMembership.Role.OWNER,
    )


def _paystack(path, *, payload=None):
    secret = settings.PAYSTACK_SECRET_KEY
    if not secret:
        raise ValueError("Paystack has not been configured.")
    headers = {"Authorization": f"Bearer {secret}", "Content-Type": "application/json"}
    try:
        if payload is None:
            result = httpx.get("https://api.paystack.co" + path,
                               headers=headers, timeout=12)
        else:
            result = httpx.post("https://api.paystack.co" + path,
                                headers=headers, json=payload, timeout=12)
        result.raise_for_status()
        reply = result.json()
        if reply.get("status") is not True:
            raise ValueError("Paystack request was not accepted.")
        return reply["data"]
    except httpx.HTTPStatusError as exc:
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
    # Paystack redirects with ?reference=... after checkout. Do not trust this
    # redirect as proof of payment: confirm the transaction server-to-server.
    callback_reference = request.GET.get("reference") or request.GET.get("trxref")
    if callback_reference:
        _verify_project_payment(request, project, callback_reference)
        return redirect("console-billing", project_id=project.pk)
    records = BillingRecord.objects.filter(
        subscription=project.subscription
    ).order_by("-created_at")[:30]
    from apps.webhooks.usage import get_current_usage

    subscription = project.subscription
    credits = int((subscription.metadata or {}).get("flex_credits", 0))
    return render(request, "dashboard/billing.html", {
        "project": project,
        "free_plan": settings.HOOKSTRIDE_FREE_PLAN,
        "flex_credits": credits if subscription.plan_code == "flex" else 0,
        "usage": get_current_usage(project),
        "membership": AccountMembership.objects.get(
            account=project.account, user=request.user, is_active=True,
        ),
        "plans": _plan_catalog(),
        "records": records,
        "active_page": "billing",
        "checkout_ready": bool(settings.PAYSTACK_SECRET_KEY.strip()),
    })


@never_cache
@login_required(login_url="console-login")
@require_POST
def paystack_checkout(request, project_id):
    require_secure_transport(request)
    if not has_mfa(request.user):
        return HttpResponseForbidden("Enable MFA before changing billing.")
    project = _project_for_owner(request.user, project_id)
    plan_code = request.POST.get("plan_code", "")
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
    record = BillingRecord.objects.create(
        subscription=project.subscription,
        provider=BillingRecord.Provider.DIRECT,
        external_id=reference, plan_code=plan_code,
        amount_minor=plan["amount_minor"], currency=plan["currency"],
        status=BillingRecord.Status.PENDING,
        occurred_at=timezone.now(),
    )
    try:
        data = _paystack("/transaction/initialize", payload={
            "email": request.user.email,
            "amount": str(plan["amount_minor"]),
            "currency": plan["currency"],
            "reference": reference,
            "callback_url": request.build_absolute_uri(
                f"/app/projects/{project.pk}/billing/"
            ),
        })
        url = data["authorization_url"]
        hostname = urlsplit(url).hostname or ""
        if urlsplit(url).scheme != "https" or not (
            hostname == "paystack.com" or hostname.endswith(".paystack.com")
        ):
            logger.error("Paystack returned an invalid checkout destination.")
            raise ValueError("Unexpected checkout destination.")
    except (ValueError, KeyError):
        record.status = BillingRecord.Status.FAILED
        record.save(update_fields=["status"])
        messages.error(
            request,
            "We couldn't start the Paystack checkout. No paid plan was activated. "
            "Please try again or contact support if the problem continues.",
        )
        return redirect("console-billing", project_id=project.pk)
    return redirect(url)


def _reconcile_verified_payment(reference):
    """Verify a Paystack reference and settle it at most once per charge.

    The provider check is deliberately outside the DB transaction. The row
    locks make a callback, manual verification and webhook safe to race.
    """
    record = BillingRecord.objects.filter(
        provider=BillingRecord.Provider.DIRECT, external_id=reference
    ).only("status").first()
    if record is None:
        return "unknown"
    if record.status == BillingRecord.Status.SUCCEEDED:
        return "already"
    if record.status == BillingRecord.Status.REFUNDED:
        return "conflict"

    payment = _paystack(f"/transaction/verify/{quote(reference, safe='')}")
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
        if not isinstance(payment, dict):
            return "mismatch"
        if payment.get("status") != "success":
            return "unpaid"
        if not (
            payment.get("reference") == reference
            and type(payment.get("amount")) is int
            and payment["amount"] == record.amount_minor
            and payment.get("currency") == record.currency
        ):
            logger.warning("Paystack settlement details do not match the recorded charge.")
            return "mismatch"
        plan = _plan_catalog().get(record.plan_code)
        if not plan or (
            record.amount_minor != plan["amount_minor"]
            or record.currency != plan["currency"]
        ):
            logger.error("Billing plan catalog no longer matches the charge.")
            return "mismatch"

        subscription = ProjectSubscription.objects.select_for_update().get(
            pk=record.subscription_id
        )
        if subscription.provider not in (
            ProjectSubscription.Provider.DIRECT,
            ProjectSubscription.Provider.MANUAL,
        ):
            logger.error("A verified direct charge conflicts with the billing provider.")
            return "conflict"
        if (
            subscription.status == ProjectSubscription.Status.ACTIVE
            and subscription.current_period_end
            and subscription.current_period_end > timezone.now()
            and subscription.plan_code != record.plan_code
        ):
            logger.error("Verified charge conflicts with active prepaid plan; review refund.")
            return "conflict"
        subscription.provider = ProjectSubscription.Provider.DIRECT
        subscription.plan_code = record.plan_code
        subscription.status = ProjectSubscription.Status.ACTIVE
        if plan.get("billing_kind") == "credits":
            metadata = dict(subscription.metadata or {})
            metadata["flex_credits"] = (
                int(metadata.get("flex_credits", 0)) + plan["credits_per_purchase"]
            )
            subscription.metadata = metadata
            subscription.current_period_end = None
            subscription.save(
                update_fields=[
                    "provider", "plan_code", "status", "current_period_end", "metadata"
                ]
            )
        else:
            now = timezone.now()
            start = max(now, subscription.current_period_end or now)
            subscription.current_period_end = start + timedelta(days=30)
            subscription.save(
                update_fields=["provider", "plan_code", "status", "current_period_end"]
            )

        project = subscription.project
        project.monthly_event_quota = plan["monthly_event_quota"]
        project.save(update_fields=["monthly_event_quota"])
        record.status = BillingRecord.Status.SUCCEEDED
        record.occurred_at = timezone.now()
        record.save(update_fields=["status", "occurred_at"])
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
        messages.info(request, "Verification is already in progress. Try again shortly.")
        return
    try:
        result = _reconcile_verified_payment(reference)
    except ValueError:
        cache.delete(cache_key)
        messages.error(request, "Paystack verification is temporarily unavailable. Retry later.")
        return

    if result in ("succeeded", "already"):
        messages.success(request, "Payment verified. Your billing plan is now updated.")
    elif result == "unpaid":
        messages.warning(
            request,
            "Paystack has not confirmed this transaction yet. Try again shortly.",
        )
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
def find_paystack_payment(request, project_id):
    """Locate a checkout in projects owned by the signed-in user.

    Searching the local ledger does NOT verify payment with Paystack or grant
    credits. Do not reveal the existence of another customer's reference.
    """
    require_secure_transport(request)
    project = _project_for_owner(request.user, project_id)
    reference = request.POST.get("reference", "").strip()
    if not re.fullmatch(r"whr_[0-9a-f]{32}", reference):
        messages.error(request, "Enter the complete Paystack reference (whr_...).")
        return redirect("console-billing", project_id=project.pk)

    record = (
        BillingRecord.objects.select_related("subscription__project__account")
        .filter(
            provider=BillingRecord.Provider.DIRECT,
            external_id=reference,
            subscription__project__is_active=True,
            subscription__project__account__is_active=True,
            subscription__project__account__memberships__user=request.user,
            subscription__project__account__memberships__is_active=True,
            subscription__project__account__memberships__role=AccountMembership.Role.OWNER,
        )
        .first()
    )
    if record is None:
        messages.warning(
            request,
            "No payment with that reference was found in projects you own. "
            "Check the complete reference in Paystack Test or Live Mode. "
            "If Paystack confirms a payment, contact billing support.",
        )
        return redirect("console-billing", project_id=project.pk)

    payment_project = record.subscription.project
    if payment_project.pk != project.pk:
        messages.info(
            request,
            "That payment belongs to a different project: "
            f"{payment_project.account.name} / {payment_project.name}. "
            "Its payment history is shown below.",
        )
    else:
        messages.info(
            request, "Payment located in this project. "
            "Use Verify with Paystack if the status is Pending or Failed.",
        )
    return redirect("console-billing", project_id=payment_project.pk)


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
    secret = settings.PAYSTACK_SECRET_KEY
    signature = request.headers.get("x-paystack-signature", "")
    if not secret or len(signature) != 128:
        return HttpResponse(status=401)
    expected = hmac.new(secret.encode(), request.body, hashlib.sha512).hexdigest()
    if not hmac.compare_digest(signature.lower(), expected):
        return HttpResponse(status=401)
    try:
        body = json.loads(request.body)
        if not isinstance(body, dict):
            return HttpResponse(status=400)
        if body.get("event") != "charge.success":
            return JsonResponse({"ok": True})
        reference = body["data"]["reference"]
        if not isinstance(reference, str) or not reference.startswith("whr_"):
            return JsonResponse({"ok": True})
    except (KeyError, TypeError, ValueError, json.JSONDecodeError):
        return HttpResponse(status=400)
    try:
        result = _reconcile_verified_payment(reference)
    except ValueError:
        # A temporary failure verifying a signed Paystack event should be
        # retried, not interpreted as a customer payment failure.
        return HttpResponse(status=503)
    if result in ("unknown", "already", "succeeded"):
        return JsonResponse({"ok": True})
    if result == "unpaid":
        return HttpResponse(status=503)
    if result == "conflict":
        return HttpResponse(status=409)
    return HttpResponse(status=400)
