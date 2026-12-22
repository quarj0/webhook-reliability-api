"""Dormant metered/recurring consent and budget rehearsal. No payment or intake hooks."""

import hashlib
import json
from datetime import UTC
from uuid import UUID

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError

from apps.billing.models import (
    MandateRehearsalConsent,
    MandateRehearsalPolicy,
    MandateRehearsalReservation,
    MandateRehearsalWindow,
)
from apps.billing.team_periods import TEAM_DURATION, period_bounds
from apps.billing.workspace_entitlements import lock_workspace
from apps.controlplane.models import AccountMembership, ProjectSubscription
from apps.webhooks.models import Project

MAX_MINOR = 2_147_483_647


def _minor(value):
    return type(value) is int and 0 < value <= MAX_MINOR


def _terms(policy):
    terms = policy.terms
    fields = {"schema_version", "currency", "window_kind", "max_window_minor", "max_item_minor"}
    if policy.purpose == "metered":
        fields.add("approved_rate_version")
    elif policy.purpose == "recurring":
        fields.update(("monthly_amount_minor", "cycle_days"))
    else:
        return None
    if (
        not isinstance(terms, dict)
        or set(terms) != fields
        or type(terms["schema_version"]) is not int
        or terms["schema_version"] != 1
        or terms["currency"] != "GHS"
        or terms["window_kind"] != "calendar_month_utc"
        or not _minor(terms["max_window_minor"])
        or not _minor(terms["max_item_minor"])
        or terms["max_item_minor"] > terms["max_window_minor"]
    ):
        return None
    if policy.purpose == "recurring" and (
        not _minor(terms["monthly_amount_minor"])
        or terms["monthly_amount_minor"] != terms["max_item_minor"]
        or type(terms["cycle_days"]) is not int
        or terms["cycle_days"] != TEAM_DURATION.days
    ):
        return None
    if policy.purpose == "metered" and (
        not isinstance(terms["approved_rate_version"], str)
        or not 1 <= len(terms["approved_rate_version"]) <= 64
    ):
        return None
    return terms


def policy_digest(policy):
    document = {
        "id": str(policy.pk),
        "purpose": policy.purpose,
        "revision": policy.revision,
        "legal_version": policy.legal_version,
        "terms": policy.terms,
    }
    return hashlib.sha256(
        json.dumps(document, sort_keys=True, separators=(",", ":")).encode(),
    ).hexdigest()


def _current(purpose, now):
    policy = (
        MandateRehearsalPolicy.objects.filter(
            purpose=purpose,
            starts_at__lte=now,
        )
        .order_by("-starts_at")
        .first()
    )
    if policy is None or policy.expires_at <= now or _terms(policy) is None:
        return None
    return policy


def _locked_project(actor, project_id):
    filters = {
        "pk": project_id,
        "is_active": True,
        "environment": Project.Environment.PRODUCTION,
        "account__is_active": True,
        "account__memberships__user": actor,
        "account__memberships__user__is_active": True,
        "account__memberships__role": AccountMembership.Role.OWNER,
        "account__memberships__is_active": True,
    }
    original = Project.objects.filter(**filters).first()
    if original is None:
        raise NotFound()
    lock_workspace(original.account_id, require_active=True)
    project = (
        Project.objects.select_related("subscription")
        .filter(
            **filters,
            account_id=original.account_id,
        )
        .first()
    )
    if project is None:
        raise NotFound()
    return project


def _consent(project, actor, consent_id):
    receipt = (
        MandateRehearsalConsent.objects.select_related("policy")
        .filter(
            pk=consent_id,
            project=project,
            actor=actor,
        )
        .first()
    )
    if receipt is None:
        raise NotFound()
    return receipt


@transaction.atomic
def approve_preview(
    actor,
    project_id,
    *,
    purpose,
    request_id,
    digest,
    legal_version,
    cap_minor,
    currency,
    accepted,
):
    """Record affirmative simulation consent only; never create a provider mandate."""
    project = _locked_project(actor, project_id)
    if type(request_id) is not UUID or accepted is not True or not _minor(cap_minor):
        raise ValidationError("Explicit consent and a valid spending limit are required.")
    prior = (
        MandateRehearsalConsent.objects.select_related("policy")
        .filter(
            project=project,
            actor=actor,
            request_id=request_id,
        )
        .first()
    )
    if prior is not None:
        if (
            prior.policy.purpose != purpose
            or prior.digest != digest
            or prior.policy.legal_version != legal_version
            or prior.cap_minor != cap_minor
            or prior.currency != currency
        ):
            raise ValidationError("Consent request already has different terms.")
        return prior

    now = timezone.now()
    policy = _current(purpose, now)
    if policy is None:
        raise NotFound("No approved rehearsal policy.")
    terms = _terms(policy)
    if (
        digest != policy_digest(policy)
        or legal_version != policy.legal_version
        or currency != terms["currency"]
        or cap_minor > terms["max_window_minor"]
    ):
        raise ValidationError("Confirm the exact current policy and maximum.")
    return MandateRehearsalConsent.objects.create(
        project=project,
        actor=actor,
        policy=policy,
        request_id=request_id,
        digest=digest,
        cap_minor=cap_minor,
        currency=currency,
        opted_in_at=now,
    )


@transaction.atomic
def withdraw_preview(actor, project_id, consent_id):
    project = _locked_project(actor, project_id)
    receipt = _consent(project, actor, consent_id)
    if receipt.revoked_at is None:
        receipt.revoked_at = timezone.now()
        receipt.save(update_fields=["revoked_at"])
        MandateRehearsalReservation.objects.filter(
            consent=receipt,
            cancelled_at__isnull=True,
        ).update(cancelled_at=receipt.revoked_at)
    return receipt


def _team_cycle(project, now):
    sub = project.subscription
    if (
        sub.plan_code != "team"
        or sub.provider != ProjectSubscription.Provider.DIRECT
        or sub.status != ProjectSubscription.Status.ACTIVE
    ):
        raise PermissionDenied("Recurring rehearsal needs a verified Team period.")
    period = period_bounds(sub, now)
    if period is None:
        raise PermissionDenied("Recurring rehearsal needs a verified Team period.")
    return period[0]


@transaction.atomic
def rehearse_reservation(actor, project_id, consent_id, *, request_id, maximum_minor):
    """Model cap use only. No attempts, charge objects, email or network effects."""
    if type(request_id) is not UUID or not _minor(maximum_minor):
        raise ValidationError("A stable request and positive minor-unit ceiling are required.")
    project = _locked_project(actor, project_id)
    receipt = _consent(project, actor, consent_id)

    # Honor an original receipt, including cancellation, across the window
    # boundary. Never retry it as a new logical renewal or spend.
    prior = MandateRehearsalReservation.objects.filter(
        window__workspace_id=project.account_id,
        request_id=request_id,
    ).first()
    if prior is not None:
        if prior.consent_id != receipt.pk or prior.amount_minor != maximum_minor:
            raise ValidationError("Reservation identity already has a different scope or amount.")
        return prior

    now = timezone.now()
    active = _current(receipt.policy.purpose, now)
    if (
        receipt.revoked_at is not None
        or not active
        or active.pk != receipt.policy_id
        or policy_digest(active) != receipt.digest
    ):
        raise PermissionDenied("Rehearsal consent needs reconfirmation.")
    terms = _terms(active)
    if maximum_minor > terms["max_item_minor"]:
        raise PermissionDenied("The scenario exceeds the agreed per-item ceiling.")
    if receipt.policy.purpose == "recurring" and maximum_minor != terms["monthly_amount_minor"]:
        raise ValidationError("Recurring scenarios must use the exact approved amount.")
    cycle = _team_cycle(project, now) if receipt.policy.purpose == "recurring" else None
    if (
        cycle
        and MandateRehearsalReservation.objects.filter(
            consent__project=project,
            renewal_cycle_start=cycle,
        ).exists()
    ):
        raise PermissionDenied("This Team period already has a rehearsal renewal.")

    # This explicitly exercises UTC monthly budgets. It is not approved
    # production price rounding, rollover, period, or invoice policy.
    start = now.astimezone(UTC).date().replace(day=1)
    window, _ = MandateRehearsalWindow.objects.get_or_create(
        workspace_id=project.account_id,
        currency=receipt.currency,
        start=start,
        defaults={"cap_minor": receipt.cap_minor},
    )
    outstanding = (
        window.mandaterehearsalreservation_set.filter(
            cancelled_at__isnull=True,
        ).aggregate(total=Sum("amount_minor"))["total"]
        or 0
    )
    if outstanding + maximum_minor > min(window.cap_minor, receipt.cap_minor):
        raise PermissionDenied("The scenario would exceed the shared spending ceiling.")
    return MandateRehearsalReservation.objects.create(
        consent=receipt,
        window=window,
        request_id=request_id,
        amount_minor=maximum_minor,
        renewal_cycle_start=cycle,
        created_at=now,
    )
