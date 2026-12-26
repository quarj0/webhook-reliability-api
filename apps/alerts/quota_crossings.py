"""Pure, non-sending quota crossing oracle for a future settled-grant adapter.

Never derive crossings from an outstanding reservation or a checkout quote.
Only a subsequently verified complete and fresh net-spend observation may be
passed by an internal billing adapter. No default thresholds are configured.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

from django.utils import timezone


@dataclass(frozen=True)
class GrantPeriod:
    workspace_id: UUID
    grant_id: UUID
    start: datetime
    end: datetime


@dataclass(frozen=True)
class SettledGrantObservation:
    scope: GrantPeriod
    limit: int
    net_spent: int
    observed_at: datetime
    complete: bool


@dataclass(frozen=True)
class QuotaCrossingState:
    scope: GrantPeriod
    notified: frozenset[int] = frozenset()
    last_observed_at: datetime | None = None


def quota_crossings(state, observation, *, thresholds, now, max_age_seconds):
    """Return (next state, exact newly crossed thresholds), with no side effects."""
    if (
        not isinstance(state, QuotaCrossingState)
        or not isinstance(observation, SettledGrantObservation)
        or not isinstance(state.scope, GrantPeriod) or observation.scope != state.scope
        or type(observation.complete) is not bool or not observation.complete
        or not isinstance(state.scope.workspace_id, UUID)
        or not isinstance(state.scope.grant_id, UUID)
        or type(observation.limit) is not int or not 0 < observation.limit <= 2**63 - 1
        or type(observation.net_spent) is not int or not 0 <= observation.net_spent <= 2**63 - 1
        or type(max_age_seconds) is not int or not 1 <= max_age_seconds <= 3600
        or not isinstance(thresholds, tuple) or not 1 <= len(thresholds) <= 100
        or not all(type(value) is int and 1 <= value <= 100 for value in thresholds)
        or tuple(sorted(set(thresholds))) != thresholds
        or not isinstance(state.notified, frozenset)
        or not all(type(value) is int and 1 <= value <= 100 for value in state.notified)
    ):
        return state, ()
    dates = (state.scope.start, state.scope.end, observation.observed_at, now)
    if state.last_observed_at is not None:
        dates += (state.last_observed_at,)
    if not all(isinstance(value, datetime) and timezone.is_aware(value) for value in dates):
        return state, ()
    if (
        not state.scope.start <= observation.observed_at <= now < state.scope.end
        or now - observation.observed_at > timedelta(seconds=max_age_seconds)
        or state.last_observed_at is not None and observation.observed_at <= state.last_observed_at
    ):
        return state, ()
    crossed = tuple(value for value in thresholds if value not in state.notified
                    and observation.net_spent * 100 >= observation.limit * value)
    return QuotaCrossingState(
        state.scope, state.notified | frozenset(crossed), observation.observed_at,
    ), crossed
