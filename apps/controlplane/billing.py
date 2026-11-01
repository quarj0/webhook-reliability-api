"""First-party Paystack checkout and signed, idempotent payment reconciliation.

Three published plans are Free, Team, and prepaid usage-based Flex.
Prices, credits, and quotas always come from trusted server configuration.
"""

import hashlib
import hmac
import json
import logging
import os
import secrets
from datetime import timedelta
from urllib.parse import urlsplit

import httpx
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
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


@csrf_exempt
@require_POST
def paystack_webhook(request):
    secret = settings.PAYSTACK_SECRET_KEY
    signature = request.headers.get("x-paystack-signature", "")
    if not secret or len(signature) != 128:
        return HttpResponse(status=401)
    expected = hmac.new(
        secret.encode(), request.body, hashlib.sha512
    ).hexdigest()
    if not hmac.compare_digest(signature.lower(), expected):
        return HttpResponse(status=401)
    try:
        data = json.loads(request.body)
        if data.get("event") != "charge.success":
            return JsonResponse({"ok": True})
        reference = data["data"]["reference"]
        if not isinstance(reference, str) or not reference.startswith("whr_"):
            return JsonResponse({"ok": True})
        # Verify independently before making paid features available.
        payment = _paystack(f"/transaction/verify/{reference}")
        with transaction.atomic():
            record = BillingRecord.objects.select_for_update().select_related(
                "subscription__project"
            ).filter(
                provider=BillingRecord.Provider.DIRECT, external_id=reference
            ).first()
            if record is None or record.status == BillingRecord.Status.SUCCEEDED:
                return JsonResponse({"ok": True})
            if not (
                payment.get("status") == "success"
                and payment.get("reference") == reference
                and payment.get("amount") == record.amount_minor
                and payment.get("currency") == record.currency
            ):
                logger.warning("Paystack settlement details did not match a pending record.")
                return HttpResponse(status=400)
            plan = _plan_catalog().get(record.plan_code)
            if not plan or (
                record.amount_minor != plan["amount_minor"]
                or record.currency != plan["currency"]
            ):
                return HttpResponse(status=400)
            subscription = ProjectSubscription.objects.select_for_update().get(
                pk=record.subscription_id
            )
            if (
                subscription.status == ProjectSubscription.Status.ACTIVE
                and subscription.current_period_end
                and subscription.current_period_end > timezone.now()
                and subscription.plan_code != record.plan_code
            ):
                logger.error("Prepaid plan mismatch; review this charge for refund.")
                return HttpResponse(status=409)
            subscription.provider = ProjectSubscription.Provider.DIRECT
            subscription.plan_code = record.plan_code
            subscription.status = ProjectSubscription.Status.ACTIVE
            if plan.get("billing_kind") == "credits":
                # Serialized by the subscription lock: repeated webhook
                # deliveries never double-credit the same payment record.
                data = dict(subscription.metadata or {})
                previous = int(data.get("flex_credits", 0))
                data["flex_credits"] = previous + plan["credits_per_purchase"]
                subscription.metadata = data
                subscription.current_period_end = None
                subscription.save(update_fields=[
                    "provider", "plan_code", "status",
                    "current_period_end", "metadata",
                ])
            else:
                start = max(
                    timezone.now(),
                    subscription.current_period_end or timezone.now(),
                )
                subscription.current_period_end = start + timedelta(days=30)
                subscription.save(update_fields=[
                    "provider", "plan_code", "status", "current_period_end"
                ])
            project = subscription.project
            project.monthly_event_quota = plan["monthly_event_quota"]
            project.save(update_fields=["monthly_event_quota"])
            record.status = BillingRecord.Status.SUCCEEDED
            record.occurred_at = timezone.now()
            record.save(update_fields=["status", "occurred_at"])
        return JsonResponse({"ok": True})
    except (KeyError, TypeError, ValueError, json.JSONDecodeError):
        return HttpResponse(status=400)
