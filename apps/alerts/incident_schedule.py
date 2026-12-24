"""Bounded fair scheduling of non-sending, verified incident observations."""
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from celery import shared_task
from django.db import transaction
from django.utils import timezone

from apps.webhooks.models import Endpoint, Project

from .incident_observations import SETTLE_SECONDS, SUPPORTED, observe_configured_incident_rule
from .models import IncidentAlertRule, IncidentAlertState

MAX_RULES_PER_TICK = 64
MAX_TICK_SECONDS = 8
CLAIM_SECONDS = 45
RETRY_SECONDS = 10


@dataclass(frozen=True)
class ObservationClaim:
    rule_id: UUID
    revision: int
    token: UUID | None
    window_end: datetime | None


def latest_closed_end(now, window_seconds):
    timestamp = int((now - timedelta(seconds=SETTLE_SECONDS)).timestamp())
    return datetime.fromtimestamp(timestamp - timestamp % window_seconds, UTC)


def first_complete_end(updated_at, window_seconds):
    # A rule edited mid-window cannot use partially pre-configuration evidence.
    timestamp = int(updated_at.timestamp())
    start = timestamp - timestamp % window_seconds
    if datetime.fromtimestamp(start, UTC) < updated_at:
        start += window_seconds
    return datetime.fromtimestamp(start + window_seconds, UTC)


@transaction.atomic
def claim_next(now):
    """Claim an oldest-due, currently eligible candidate; no network under lock."""
    rule = (
        IncidentAlertRule.objects.select_for_update(skip_locked=True, of=("self",))
        .filter(enabled=True, kind__in=SUPPORTED, observation_due_at__lte=now)
        .only("id", "project_id", "destination_id", "revision", "window_seconds", "updated_at")
        .order_by("observation_due_at", "pk").first()
    )
    if rule is None:
        return None
    seconds = rule.window_seconds
    token = None
    end = None
    # Do not select via an unbounded join over archived/foreign candidates.
    # Examine only this indexed oldest-due rule, then do exact primary-key
    # project/destination reads. The adapter still proves full locked authority.
    if (
        not 60 <= seconds <= 3600 or seconds % 60
        or not Project.objects.filter(
            pk=rule.project_id, is_active=True, account__is_active=True,
            environment=Project.Environment.PRODUCTION, django_admission_epoch__isnull=False,
        ).exists()
        or not Endpoint.objects.filter(
            pk=rule.destination_id, project_id=rule.project_id, is_active=True,
            transport=Endpoint.Transport.HTTP,
        ).exists()
    ):
        due = now + timedelta(minutes=1)
    else:
        end = latest_closed_end(now, seconds)
        first_end = first_complete_end(rule.updated_at, seconds)
        if end < first_end:
            due = first_end + timedelta(seconds=SETTLE_SECONDS)
        else:
            token = uuid4()
            due = now + timedelta(seconds=CLAIM_SECONDS)
    # Avoid auto_now on configuration: scheduling is not a revision change.
    IncidentAlertRule.objects.filter(pk=rule.pk, revision=rule.revision).update(
        observation_due_at=due, observation_claim=token,
    )
    return ObservationClaim(rule.pk, rule.revision, token, end)


@transaction.atomic
def finish_claim(claim, now):
    """Reschedule only the current, still-live claim of the unchanged rule."""
    if claim.token is None or claim.window_end is None:
        return
    rule = IncidentAlertRule.objects.select_for_update().filter(
        pk=claim.rule_id, revision=claim.revision, enabled=True,
        observation_claim=claim.token,
    ).first()
    # A lock wait can outlive the claim even when nobody has replaced it.
    now = max(now, timezone.now())
    if rule is None or rule.observation_due_at <= now:
        return
    observed_end = IncidentAlertState.objects.filter(
        rule=rule, revision=claim.revision,
    ).values_list("last_window_end", flat=True).first()
    if observed_end is not None and observed_end >= claim.window_end:
        due = max(
            now + timedelta(seconds=1),
            observed_end + timedelta(seconds=rule.window_seconds + SETTLE_SECONDS),
        )
    else:
        # Failed/missing reads do not advance the evaluator's durable window.
        # Moving this rule's next attempt forward lets older peers progress.
        due = now + timedelta(seconds=RETRY_SECONDS)
    IncidentAlertRule.objects.filter(pk=rule.pk).update(
        observation_due_at=due, observation_claim=None,
    )


@shared_task(ignore_result=True)
def observe_due_incident_rules():
    """Bound total work per tick; a crashed claimant becomes eligible on expiry.

    The adapter and evaluator both revalidate scope, revision and the exact
    still-live scheduling claim. Failed transport/evidence cannot advance the
    evaluator; missing windows reset consecutive streaks. No outbox or send.
    """
    deadline = time.monotonic() + MAX_TICK_SECONDS
    for _ in range(MAX_RULES_PER_TICK):
        if time.monotonic() >= deadline:
            break
        claim = claim_next(timezone.now())
        if claim is None:
            break
        if claim.token is None:
            continue
        try:
            observe_configured_incident_rule(
                claim.rule_id, scheduler_claim=(claim.token, claim.revision),
            )
        finally:
            finish_claim(claim, timezone.now())
