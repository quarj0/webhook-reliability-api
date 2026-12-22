from datetime import UTC, datetime, timedelta

import pytest

from apps.destinations.dispatch_observation import validate_dispatch_observation
from apps.events.go_history import _retry_policy_summary


def test_managed_dispatch_readback_distinguishes_configured_cap_and_proven_capacity():
    observed = datetime(2026, 12, 22, 19, 0, tzinfo=UTC)
    next_at = (observed + timedelta(seconds=30)).isoformat()
    evidence = {
        "policy_revision": 1, "concurrency_mode": "fixed",
        "configured_max_concurrency": 4, "active_dispatch_permits": 2,
        "rate_state": "blocked", "rate_next_eligible_at": next_at,
        "private_cursor": "not-forwarded",
    }
    result = validate_dispatch_observation(evidence, 4, observed.isoformat())
    assert result == {key: value for key, value in evidence.items() if key != "private_cursor"}
    assert validate_dispatch_observation(None, None, observed.isoformat()) is None
    with pytest.raises(ValueError):
        validate_dispatch_observation(evidence, 2, observed.isoformat())
    for values in (
        {"rate_state": "ready"},
        {"rate_next_eligible_at": observed.isoformat()},
        {"configured_max_concurrency": True},
        {"policy_revision": -1},
    ):
        with pytest.raises(ValueError):
            validate_dispatch_observation({**evidence, **values}, 4, observed.isoformat())
    adaptive = {**evidence, "concurrency_mode": "adaptive", "active_dispatch_permits": 6}
    assert validate_dispatch_observation(adaptive, 2, observed.isoformat())[
        "active_dispatch_permits"
    ] == 6


def test_retry_history_only_preserves_allowlisted_real_evidence_and_never_held_snapshot():
    known = {
        "transport": "http", "status": "pending",
        "retry_policy_revision": 7, "dispatch_block_reason": "receiver_identity_changed",
        "queue_available_at": "2026-12-22T19:04:00Z",
        "retry_snapshot": {"secret": "never-returned"}, "retry_receiver_sha256": "private",
    }
    assert _retry_policy_summary(known) == {
        "terminal_reason": None, "dispatch_block_reason": "receiver_identity_changed",
        "retry_policy_revision": 7, "queue_available_at": known["queue_available_at"],
    }
    terminal = {**known, "status": "failed", "terminal_reason": "retry_age_exhausted"}
    assert _retry_policy_summary(terminal) == {
        "terminal_reason": "retry_age_exhausted", "dispatch_block_reason": None,
        "retry_policy_revision": 7, "queue_available_at": None,
    }
    for held in ("held_for_credits", "expired_for_credits"):
        held_result = _retry_policy_summary({**known, "status": held})
        assert all(value is None for value in held_result.values())
    assert all(value is None for value in _retry_policy_summary({
        **known, "dispatch_block_reason": "raw secret", "retry_policy_revision": True,
        "queue_available_at": "2026-12-22T19:04:00",
    }).values())
    assert all(value is None for value in _retry_policy_summary({"transport": "polling"}).values())
