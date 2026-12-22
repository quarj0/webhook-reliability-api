"""Validate proven applied dispatch state from the exact scoped Go snapshot."""

from django.utils.dateparse import parse_datetime
from django.utils.timezone import is_aware


def validate_dispatch_observation(value, concurrency, observed_at):
    # Old Go versions and not-yet-observed policy generations have no evidence.
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError
    revision = value["policy_revision"]
    mode = value["concurrency_mode"]
    cap = value["configured_max_concurrency"]
    active = value["active_dispatch_permits"]
    rate_state = value["rate_state"]
    next_eligible = value["rate_next_eligible_at"]
    if (
        type(revision) is not int or not 0 <= revision < 2**53
        or mode not in ("adaptive", "fixed")
        or type(cap) is not int or not 1 <= cap <= 8
        or type(concurrency) is not int or not 1 <= concurrency <= cap
        or (mode == "fixed" and concurrency != cap)
        or type(active) is not int or not 0 <= active < 2**53
        or rate_state not in ("unknown", "unlimited", "ready", "blocked")
    ):
        raise ValueError
    if rate_state == "blocked":
        if not isinstance(next_eligible, str) or len(next_eligible) > 64:
            raise ValueError
        due = parse_datetime(next_eligible)
        observed = parse_datetime(observed_at)
        if due is None or observed is None or not is_aware(due) or not due > observed:
            raise ValueError
    elif next_eligible is not None:
        raise ValueError
    return {
        "policy_revision": revision,
        "concurrency_mode": mode,
        "configured_max_concurrency": cap,
        "active_dispatch_permits": active,
        "rate_state": rate_state,
        "rate_next_eligible_at": next_eligible,
    }
