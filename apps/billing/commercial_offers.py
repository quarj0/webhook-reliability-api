"""Dormant commercial catalog/consent authority. No provider action is initiated here."""

import hashlib
import json
import re
import secrets
from datetime import datetime, timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import APIException, NotFound, PermissionDenied, ValidationError

from apps.billing.go_escrow_balances import outstanding_flex_credits
from apps.billing.models import CommercialOfferVersion, CommercialQuoteConsent
from apps.billing.purchase_terms import TEAM_PERIOD_DAYS, snapshot_plan, snapshot_purchase_terms
from apps.billing.renewal import (
    checkout_integration_identity,
    note_unissued_checkout,
    reserve_checkout,
)
from apps.billing.workspace_entitlements import lock_workspace
from apps.controlplane.models import AccountMembership, BillingRecord, ProjectSubscription
from apps.webhooks.models import Project

PLAN_CODES = ("flex", "team")
OFFER_SCHEMA_VERSION = 1
QUOTE_TTL = timedelta(minutes=15)
OFFER_REFERENCE_PREFIX = "whr-offer-"
REFERENCE = re.compile(OFFER_REFERENCE_PREFIX + r"[0-9a-f]{32}")
CONSENT_VERSION = re.compile(r"[a-zA-Z0-9_.:-]{1,64}")
MAX_INT = 2_147_483_647


class StaleCommercialQuote(APIException):
    status_code = 409
    default_detail = (
        "The quote is no longer available. Review current terms and request a new quote."
    )
    default_code = "commercial_quote_stale"


def is_commercial_reference(value):
    return isinstance(value, str) and REFERENCE.fullmatch(value) is not None


def _exact_int(value, minimum=1):
    return type(value) is int and minimum <= value <= MAX_INT


def grant_terms(offer):
    """Authorize only known one-time fixed-money terms with exact existing grant semantics."""
    terms = offer.offer_terms
    keys = {
        "schema_version",
        "amount_minor",
        "currency",
        "billing_kind",
        "monthly_event_quota",
        "credits_per_purchase",
        "period_days",
    }
    if (
        not isinstance(terms, dict)
        or terms.keys() != keys
        or not _exact_int(terms["schema_version"])
        or terms["schema_version"] != OFFER_SCHEMA_VERSION
        or not _exact_int(terms["amount_minor"], 100)
        or terms["currency"] != "GHS"
        or not CONSENT_VERSION.fullmatch(offer.consent_version)
    ):
        return None
    if offer.plan_code == "flex":
        valid = (
            terms["billing_kind"] == "credits"
            and terms["monthly_event_quota"] is None
            and _exact_int(terms["credits_per_purchase"])
            and type(terms["period_days"]) is int
            and terms["period_days"] == 0
        )
    elif offer.plan_code == "team":
        valid = (
            terms["billing_kind"] == "period"
            and _exact_int(terms["monthly_event_quota"])
            and type(terms["credits_per_purchase"]) is int
            and terms["credits_per_purchase"] == 0
            and type(terms["period_days"]) is int
            and terms["period_days"] == TEAM_PERIOD_DAYS
        )
    else:
        return None
    return snapshot_plan(terms) if valid else None


def offer_digest(offer):
    payload = {
        "offer": str(offer.pk),
        "plan_code": offer.plan_code,
        "revision": offer.revision,
        "consent_version": offer.consent_version,
        "terms": offer.offer_terms,
    }
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode(),
    ).hexdigest()


def current_offer(plan_code, *, now):
    # Choose newest effective row first, THEN validate it. An expired or malformed
    # replacement must never resurrect a previous version still inside its old dates.
    offer = (
        CommercialOfferVersion.objects.filter(
            plan_code=plan_code,
            effective_from__lte=now,
            approved_at__lte=now,
        )
        .order_by("-effective_from")
        .first()
    )
    if offer is None or offer.effective_until <= now or grant_terms(offer) is None:
        return None
    return offer


def owner_project(actor, project_id):
    project = (
        Project.objects.select_related("subscription")
        .filter(
            pk=project_id,
            is_active=True,
            environment=Project.Environment.PRODUCTION,
            account__is_active=True,
            account__memberships__user=actor,
            account__memberships__role=AccountMembership.Role.OWNER,
            account__memberships__is_active=True,
        )
        .first()
    )
    if project is None:
        raise NotFound()
    return project


def _locked_owner_project(actor, project_id):
    original = owner_project(actor, project_id)
    lock_workspace(original.account_id, require_active=True)
    project = owner_project(actor, project_id)
    if project.account_id != original.account_id:
        raise NotFound()
    return project


def scoped_quote(actor, project_id, quote_id, *, lock=False):
    owner_project(actor, project_id)
    quotes = CommercialQuoteConsent.objects.select_related("offer")
    if lock:
        quotes = quotes.select_for_update(of=("self",))
    quote = quotes.filter(pk=quote_id, project_id=project_id, owner_id=actor.pk).first()
    if quote is None:
        raise NotFound()
    return quote


def _require_current_quote(quote, now):
    if (
        quote.revoked_at is not None
        or not quote.issued_at <= now < quote.expires_at
        or quote.terms_digest != offer_digest(quote.offer)
    ):
        raise StaleCommercialQuote()
    current = current_offer(quote.offer.plan_code, now=now)
    if current is None or current.pk != quote.offer_id:
        raise StaleCommercialQuote()
    return grant_terms(current)


@transaction.atomic
def issue_quote(actor, project_id, plan_code):
    project = _locked_owner_project(actor, project_id)
    now = timezone.now()
    offer = current_offer(plan_code, now=now)
    if offer is None:
        raise NotFound("No approved current offer is available.")
    existing = (
        CommercialQuoteConsent.objects.filter(
            owner=actor,
            project=project,
            offer=offer,
            revoked_at__isnull=True,
            expires_at__gt=now,
        )
        .order_by("-issued_at")
        .first()
    )
    if existing is not None:
        return existing
    return CommercialQuoteConsent.objects.create(
        owner=actor,
        project=project,
        offer=offer,
        terms_digest=offer_digest(offer),
        issued_at=now,
        expires_at=min(offer.effective_until, now + QUOTE_TTL),
    )


@transaction.atomic
def confirm_quote(actor, project_id, quote_id, *, digest, amount, currency, consent_version):
    _locked_owner_project(actor, project_id)
    quote = scoped_quote(actor, project_id, quote_id, lock=True)
    now = timezone.now()
    plan = _require_current_quote(quote, now)
    if (
        digest != quote.terms_digest
        or amount != plan["amount_minor"]
        or currency != plan["currency"]
        or consent_version != quote.offer.consent_version
    ):
        raise StaleCommercialQuote()
    if quote.consented_at is None:
        quote.consented_at = now
        quote.save(update_fields=["consented_at"])
    return quote


@transaction.atomic
def withdraw_consent(actor, project_id, quote_id):
    _locked_owner_project(actor, project_id)
    quote = scoped_quote(actor, project_id, quote_id, lock=True)
    if quote.record_id:
        raise ValidationError("An authorized purchase must be reconciled before cancellation.")
    if quote.revoked_at is None:
        quote.revoked_at = timezone.now()
        quote.save(update_fields=["revoked_at"])
    return quote


def _prevent_unsafe_plan_switch(project, code, now):
    subscription = project.subscription
    if subscription.provider not in (
        ProjectSubscription.Provider.DIRECT,
        ProjectSubscription.Provider.MANUAL,
    ):
        raise PermissionDenied("Switch billing providers before checkout.")
    if code != subscription.plan_code and (
        (
            subscription.status == ProjectSubscription.Status.ACTIVE
            and (subscription.current_period_end and subscription.current_period_end > now)
        )
        or (
            subscription.plan_code == "flex"
            and (
                outstanding_flex_credits(subscription.pk)
                or int((subscription.metadata or {}).get("flex_credits", 0)) > 0
            )
        )
    ):
        raise PermissionDenied("An existing prepaid allowance must be honored before switching.")


@transaction.atomic
def reserve_consented_charge(actor, project_id, quote_id):
    """Internal future checkout boundary, not a provider initialization or public endpoint."""
    project = _locked_owner_project(actor, project_id)
    quote = scoped_quote(actor, project_id, quote_id, lock=True)
    now = timezone.now()
    plan = _require_current_quote(quote, now)
    if quote.consented_at is None:
        raise PermissionDenied("Explicit one-time purchase confirmation is required.")
    if quote.record_id:
        return BillingRecord.objects.get(pk=quote.record_id)
    identity = checkout_integration_identity()
    if not identity or settings.HOOKSTRIDE_BILLING_RESERVATIONS_PAUSED:
        raise PermissionDenied("Payment initialization is unavailable.")
    _prevent_unsafe_plan_switch(project, quote.offer.plan_code, now)
    if (
        BillingRecord.objects.filter(
            subscription__project__account_id=project.account_id,
            status__in=[BillingRecord.Status.UNVERIFIED, BillingRecord.Status.PENDING],
        )
        .exclude(plan_code="notification_credits")
        .exists()
    ):
        raise ValidationError("An existing workspace payment is awaiting verification.")
    record = reserve_checkout(
        project,
        actor,
        reference=OFFER_REFERENCE_PREFIX + secrets.token_hex(16),
        plan_code=quote.offer.plan_code,
        plan=plan,
    )
    record.purchase_terms = snapshot_purchase_terms(plan)
    record.save(update_fields=["purchase_terms"])
    quote.authorized_at = now
    quote.record = record
    quote.provider_identity = identity
    quote.save(update_fields=["authorized_at", "record", "provider_identity"])
    note_unissued_checkout(record.external_id, identity)
    return record


def commercial_charge_anchor(record):
    """Resolve an unaltered consent, copied price, and original provider integration."""
    if not is_commercial_reference(record.external_id):
        return None
    quote = (
        CommercialQuoteConsent.objects.select_related("offer")
        .filter(
            record=record,
            project_id=record.subscription.project_id,
            revoked_at__isnull=True,
        )
        .first()
    )
    if (
        quote is None
        or quote.consented_at is None
        or quote.authorized_at is None
        or quote.terms_digest != offer_digest(quote.offer)
        or quote.offer.plan_code != record.plan_code
        or quote.provider_identity != checkout_integration_identity()
        or not quote.issued_at <= quote.consented_at <= quote.authorized_at < quote.expires_at
    ):
        return None
    terms = grant_terms(quote.offer)
    if (
        not terms
        or record.reserved_plan != terms
        or record.purchase_terms != snapshot_purchase_terms(terms)
    ):
        return None
    if (record.amount_minor, record.currency) != (terms["amount_minor"], terms["currency"]):
        return None
    return quote


def validate_settlement_authority(record, provider_payment):
    """Only consume a verified Paystack payload, not a client/webhook body."""
    quote = commercial_charge_anchor(record)
    if quote is None:
        return False
    paid_text = provider_payment.get("paid_at")
    if not isinstance(paid_text, str) or len(paid_text) > 40:
        return False
    try:
        paid_at = datetime.fromisoformat(paid_text)
    except ValueError:
        return False
    return timezone.is_aware(paid_at) and quote.authorized_at <= paid_at < quote.expires_at
