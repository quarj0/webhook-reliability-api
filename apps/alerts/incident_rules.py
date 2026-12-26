"""Deterministic, non-sending R3 incident evaluation.

Only an internal, separately verified observation adapter may call the
evaluator. No HTTP route accepts measurement data or creates occurrences.
"""
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

from django.contrib.auth import get_user_model
from django.db import DatabaseError, transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.crypto import salted_hmac

from apps.controlplane.models import AccountMembership
from apps.webhooks.models import Account, Endpoint, Project

from .channels import FANOUT, channel_defaults
from .fanout_settings import eligible_channels
from .models import (
    FailureAlertPreference,
    IncidentAlertOccurrence,
    IncidentAlertRule,
    IncidentAlertState,
    ProjectAlertChannel,
    ProjectNotificationChannel,
    RecoveryAlertPreference,
)
from .recovery_tasks import available
from .tasks import owner_is_verified

# Serialization/evaluation engineering bounds, not pricing or plan features.
MAX_VALUE = 2**31 - 1
KIND_MAX = {kind: 10000 if kind == "failure_rate_bps" else MAX_VALUE
            for kind in IncidentAlertRule.Kind.values}
RULE_FIELDS = ("enabled", "enter_threshold", "exit_threshold", "window_seconds",
               "min_samples", "open_windows", "close_windows")


def valid_rule(kind, values):
    if kind not in KIND_MAX or set(values) != set(RULE_FIELDS):
        return False
    if type(values["enabled"]) is not bool or any(
        type(values[field]) is not int for field in RULE_FIELDS if field != "enabled"
    ):
        return False
    return (
        0 <= values["exit_threshold"] < values["enter_threshold"] <= KIND_MAX[kind]
        and 60 <= values["window_seconds"] <= 3600 and values["window_seconds"] % 60 == 0
        and 1 <= values["min_samples"] <= 1000000
        and 2 <= values["open_windows"] <= 24 and 2 <= values["close_windows"] <= 24
    )


def locked_scope(project_id, destination_id, owner_id):
    """Lock exact scope, then serialize the recipient identity with email changes."""
    account_id = Project.objects.filter(pk=project_id).values_list("account_id", flat=True).first()
    if account_id is None:
        return None
    account = Account.objects.select_for_update(no_key=True).filter(
        pk=account_id, is_active=True,
    ).first()
    if account is None:
        return None
    project = Project.objects.select_for_update(no_key=True).filter(
        pk=project_id, account=account, is_active=True, environment=Project.Environment.PRODUCTION,
    ).first()
    if project is None:
        return None
    destination = Endpoint.objects.select_for_update(no_key=True).filter(
        pk=destination_id, project=project, transport=Endpoint.Transport.HTTP,
    ).first()
    if destination is None:
        return None
    # Account erasure, session revocation and email confirmation take the
    # user lock first. Never wait for that row in inverted order; a busy
    # identity is not authority to evaluate or mutate incident state.
    try:
        with transaction.atomic():
            owner = get_user_model().objects.select_for_update(
                no_key=True, nowait=True,
            ).filter(pk=owner_id, is_active=True).first()
    except DatabaseError:
        return None
    if owner is None:
        return None
    membership = AccountMembership.objects.select_for_update(no_key=True).filter(
        account=account, user_id=owner_id, is_active=True, role=AccountMembership.Role.OWNER,
    ).first()
    if membership is None:
        return None
    return project, destination


def authority_stamp(project, owner_id):
    """Caller holds locked_scope, including the current recipient's user row."""
    # Rule opt-in is separate from the existing verified notification preference.
    # An owner/channel/opt-in change invalidates consecutive observations.
    failure = FailureAlertPreference.objects.select_for_update(of=("self",)).select_related(
        "owner", "project__account",
    ).filter(project=project, enabled=True, owner_id=owner_id).first()
    if failure is not None and owner_is_verified(failure):
        stamp = ("failure", str(failure.pk), failure.updated_at.isoformat())
        owner = failure.owner
    else:
        recovery = RecoveryAlertPreference.objects.select_for_update(of=("self",)).select_related(
            "owner", "project__account",
        ).filter(project=project, enabled=True, owner_id=owner_id, enabled_at__isnull=False).first()
        if recovery is None or not available(project) or not owner_is_verified(recovery):
            return None
        stamp = ("recovery", str(recovery.pk), recovery.enabled_at.isoformat())
        owner = recovery.owner
    valid = eligible_channels(project)
    choice = channel_defaults(project.pk, owner_id)
    kind = choice.get("channel_kind", "email")
    revision = choice.get("channel_revision")
    if kind == FANOUT:
        rows = list(ProjectAlertChannel.objects.filter(
            project=project, owner_id=owner_id, enabled=True, kind__in=valid,
        ).filter(Q(kind="email") | ~Q(ciphertext="")).order_by("kind").values_list(
            "kind", "revision",
        ))
        channels = tuple((key, str(value)) for key, value in rows)
    elif kind == "email" and revision is None:
        channels = (("email", "default"),)
    elif kind in valid and revision and ProjectNotificationChannel.objects.filter(
        project=project, owner_id=owner_id, kind=kind, revision=revision,
    ).exclude(ciphertext="").exists():
        channels = ((kind, str(revision)),)
    else:
        channels = ()
    if not channels:
        return None
    # The verified email-change transaction locks this same owner row and
    # rotates the unusable password generation (including A -> B -> A).
    # Bind authority without storing the recipient, password or auth hash;
    # a domain-separated keyed digest cannot be used to guess addresses.
    recipient_generation = (
        str(owner.pk), owner.email.strip(), owner.get_session_auth_hash(),
    )
    return salted_hmac(
        "hookstride.incident-authority.v2", repr((stamp, channels, recipient_generation)),
        algorithm="sha256",
    ).hexdigest()


@dataclass(frozen=True)
class VerifiedIncidentWindow:
    """Internal value after the future private adapter proves exact scope."""
    project_id: UUID
    destination_id: UUID
    revision: int
    kind: str
    start: datetime
    end: datetime
    observed_at: datetime
    value: int
    sample_count: int


def _aware(value):
    return isinstance(value, datetime) and timezone.is_aware(value)


def valid_window(rule, window, now):
    if not isinstance(window, VerifiedIncidentWindow) or not all(
        _aware(value) for value in (window.start, window.end, window.observed_at, now)
    ):
        return False
    if (
        window.project_id != rule.project_id or window.destination_id != rule.destination_id
        or type(window.revision) is not int or window.revision != rule.revision
        or window.kind != rule.kind or type(window.value) is not int
        or not 0 <= window.value <= KIND_MAX[rule.kind]
        or type(window.sample_count) is not int or not 0 <= window.sample_count <= 2**63 - 1
    ):
        return False
    try:
        return (
            window.end.astimezone(UTC) - window.start.astimezone(UTC)
            == timedelta(seconds=rule.window_seconds)
            and window.end.microsecond == 0
            and int(window.end.timestamp()) % rule.window_seconds == 0
            and window.end <= window.observed_at <= now
            and now - window.end <= timedelta(seconds=2 * rule.window_seconds)
            and window.start >= rule.updated_at
        )
    except (OverflowError, ValueError):
        return False


@transaction.atomic
def evaluate_verified_window(rule_id, observation, *, now=None):
    """Persist at most one logical occurrence. No outbox or external sender."""
    now = now or timezone.now()
    hint = IncidentAlertRule.objects.filter(pk=rule_id).values(
        "project_id", "destination_id", "owner_id",
    ).first()
    if hint is None:
        return None
    scope = locked_scope(**hint)
    if scope is None:
        return None
    project, destination = scope
    stamp = authority_stamp(project, hint["owner_id"]) if destination.is_active else None
    rule = IncidentAlertRule.objects.select_for_update().filter(
        pk=rule_id, project=project, destination=destination, owner_id=hint["owner_id"],
    ).first()
    if rule is None or not rule.enabled:
        return None
    if not valid_rule(rule.kind, {field: getattr(rule, field) for field in RULE_FIELDS}):
        return None
    state, _ = IncidentAlertState.objects.select_for_update().get_or_create(
        rule=rule, defaults={"revision": rule.revision, "authority_stamp": stamp or "",
                             "authority_since": now},
    )
    if state.revision != rule.revision:
        state.revision = rule.revision
        state.generation = 0
        state.last_window_end = None
        state.active = False
        state.open_streak = state.close_streak = 0
        state.authority_since = now
    if stamp is None or state.authority_stamp != stamp:
        state.authority_stamp = stamp or ""
        state.authority_since = now
        # No false recovery after a policy/channel/recipient was removed.
        state.active = False
        state.open_streak = state.close_streak = 0
        state.last_window_end = None
        state.save()
        if stamp is None:
            return None
    if not valid_window(rule, observation, now) or observation.start < state.authority_since:
        return None
    end = observation.end.astimezone(UTC)
    if state.last_window_end and end <= state.last_window_end:
        return None
    if state.last_window_end is None or state.last_window_end != observation.start:
        state.open_streak = state.close_streak = 0
    state.last_window_end = end
    phase = None
    threshold = None
    if observation.sample_count < rule.min_samples:
        state.open_streak = state.close_streak = 0
    elif state.active:
        state.close_streak = (
            state.close_streak + 1 if observation.value <= rule.exit_threshold else 0
        )
        if state.close_streak >= rule.close_windows:
            state.active = False
            state.open_streak = state.close_streak = 0
            phase, threshold = "closed", rule.exit_threshold
    else:
        state.open_streak = (
            state.open_streak + 1 if observation.value >= rule.enter_threshold else 0
        )
        if state.open_streak >= rule.open_windows:
            state.active = True
            state.generation += 1
            state.open_streak = state.close_streak = 0
            phase, threshold = "opened", rule.enter_threshold
    state.save()
    if phase is None:
        return None
    occurrence, created = IncidentAlertOccurrence.objects.get_or_create(
        rule=rule, revision=rule.revision, generation=state.generation, phase=phase,
        defaults={"window_end": end, "observed_at": observation.observed_at,
                  "authority_stamp": state.authority_stamp,
                  "observed_value": observation.value, "sample_count": observation.sample_count,
                  "threshold": threshold},
    )
    return occurrence if created else None
