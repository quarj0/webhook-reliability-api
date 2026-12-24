"""Read-only adapter for exact private Go incident observation receipts.

No public observation input, notification send, or budget reservation is
installed by this module. The separately bounded scheduler may claim this read.
"""
import json
import time
from datetime import UTC, datetime, timedelta

import httpx
from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from apps.events import go_history

from .incident_rules import (
    KIND_MAX,
    RULE_FIELDS,
    VerifiedIncidentWindow,
    authority_stamp,
    evaluate_verified_window,
    locked_scope,
    valid_rule,
)
from .models import IncidentAlertRule

MAX_RECEIPT_BYTES = 4096
MAX_RECEIPT_READ_SECONDS = 5
MAX_COMMITTED_RESPONSES = 20000
SETTLE_SECONDS = 30
MAX_RECEIPT_AGE = timedelta(seconds=15)
SUPPORTED = {"failure_rate_bps", "receiver_p95_ms"}
RECEIPT_FIELDS = {
    "project", "destination", "kind", "window_start", "window_end",
    "observed_at", "served_at", "observation_age_ms", "complete", "reason",
    "http_responses", "non_success_responses", "receiver_timing_samples", "receiver_p95_us",
}


def _unique_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate incident receipt field")
        result[key] = value
    return result


def _timestamp(value):
    if not isinstance(value, str) or not 0 < len(value) <= 64:
        raise ValueError("Invalid incident timestamp")
    parsed = parse_datetime(value)
    if parsed is None or not timezone.is_aware(parsed):
        raise ValueError("Invalid incident timestamp")
    return parsed.astimezone(UTC)


def _read(project, destination_id, end, seconds):
    path = f"destinations/{destination_id}/incident-observation/"
    # Fixed private operation, exact UUID from the persisted rule, existing
    # configured origin validation. There is deliberately no legacy fallback.
    legacy = go_history.go_api_url(path)
    url = legacy.removesuffix("/api/v1/" + path) + "/internal/v2/history/" + path
    headers = {
        "Authorization": f"Bearer {go_history.project_history_token(project)}",
        "X-Hookstride-Project": str(project.pk),
    }
    deadline = time.monotonic() + MAX_RECEIPT_READ_SECONDS
    with go_history._client.stream("GET", url, params={
        "end": str(int(end.timestamp())), "window_seconds": str(seconds),
    }, headers=headers) as response:
        if (
            time.monotonic() >= deadline or response.status_code != 200
            or response.headers.get("X-Hookstride-Data-Plane") != "go"
            or response.headers.get("X-Hookstride-Private-History-V2") != "1"
        ):
            return None
        body = bytearray()
        for chunk in response.iter_bytes():
            if time.monotonic() >= deadline or len(body) + len(chunk) > MAX_RECEIPT_BYTES:
                return None
            body.extend(chunk)
        return json.loads(body, object_pairs_hook=_unique_fields)


def _verified_window(rule, receipt, end, now):
    """No guessed zero, partial ratio, unverified scope or historical queue gauge."""
    if (
        not isinstance(receipt, dict) or set(receipt) != RECEIPT_FIELDS
        or receipt["project"] != str(rule.project_id)
        or receipt["destination"] != str(rule.destination_id)
        or receipt["kind"] != "http_response_attempt_outcomes_v1"
        or receipt["complete"] is not True or receipt["reason"] != "complete"
    ):
        return None
    try:
        start = _timestamp(receipt["window_start"])
        observed = _timestamp(receipt["observed_at"])
        served = _timestamp(receipt["served_at"])
        age = receipt["observation_age_ms"]
        if (
            _timestamp(receipt["window_end"]) != end
            or start != end - timedelta(seconds=rule.window_seconds)
            or not end + timedelta(seconds=SETTLE_SECONDS) <= observed <= served <= now
            or now - observed > MAX_RECEIPT_AGE
            or now - end > timedelta(seconds=2 * rule.window_seconds)
            or type(age) is not int or age < 0
            or abs(age - int((served-observed).total_seconds()*1000)) > 1
        ):
            return None
    except (ValueError, OverflowError, TypeError):
        return None
    count = receipt["http_responses"]
    failures = receipt["non_success_responses"]
    measured = receipt["receiver_timing_samples"]
    p95 = receipt["receiver_p95_us"]
    if (
        type(count) is not int or not 0 < count <= MAX_COMMITTED_RESPONSES
        or type(failures) is not int or not 0 <= failures <= count
        or type(measured) is not int or not 0 <= measured <= count
        or (p95 is not None and (
            type(p95) is not int or not 0 <= p95 <= 2**63 - 1 or measured != count
        ))
        or (measured == count and p95 is None)
    ):
        return None
    if rule.kind == "failure_rate_bps":
        value = failures * 10000 // count
    elif rule.kind == "receiver_p95_ms" and measured == count and p95 is not None:
        value = (p95 + 999) // 1000
    else:
        return None
    if value > KIND_MAX[rule.kind]:
        return None
    return VerifiedIncidentWindow(
        project_id=rule.project_id, destination_id=rule.destination_id, revision=rule.revision,
        kind=rule.kind, start=start, end=end, observed_at=observed, value=value, sample_count=count,
    )


@transaction.atomic
def _eligible_rule(rule_id, *, scheduler_claim=None):
    hint = IncidentAlertRule.objects.filter(pk=rule_id, enabled=True, kind__in=SUPPORTED).values(
        "project_id", "destination_id", "owner_id",
    ).first()
    if hint is None:
        return None
    scope = locked_scope(**hint)
    if scope is None:
        return None
    project, destination = scope
    if project.django_admission_epoch is None or not destination.is_active:
        return None
    stamp = authority_stamp(project, hint["owner_id"])
    if stamp is None:
        return None
    rule = IncidentAlertRule.objects.select_for_update().filter(
        pk=rule_id, project=project, destination=destination, owner_id=hint["owner_id"],
        enabled=True, kind__in=SUPPORTED,
    ).first()
    if rule is None or not valid_rule(
        rule.kind, {field: getattr(rule, field) for field in RULE_FIELDS},
    ):
        return None
    if scheduler_claim is not None and (
        (rule.observation_claim, rule.revision) != scheduler_claim
        or rule.observation_due_at <= timezone.now()
    ):
        return None
    return project, rule


def observe_configured_incident_rule(rule_id, *, now=None, scheduler_claim=None):
    """Internal opt-in read; no locks during Go I/O and no external notification."""
    scope = _eligible_rule(rule_id, scheduler_claim=scheduler_claim)
    if scope is None:
        return None
    project, rule = scope
    requested_at = now or timezone.now()
    if not timezone.is_aware(requested_at):
        return None
    end_seconds = int((requested_at-timedelta(seconds=SETTLE_SECONDS)).timestamp())
    end = datetime.fromtimestamp(end_seconds - end_seconds % rule.window_seconds, UTC)
    try:
        receipt = _read(project, rule.destination_id, end, rule.window_seconds)
    except (httpx.HTTPError, ValueError, go_history.GoHistoryUnavailable):
        return None
    checked_at = now or timezone.now()
    observation = _verified_window(rule, receipt, end, checked_at)
    if observation is None:
        return None
    # The evaluator repeats exact current member, preference, channel,
    # revision and project/destination checks under the state row lock.
    return evaluate_verified_window(
        rule.pk, observation, now=checked_at, scheduler_claim=scheduler_claim,
    )
