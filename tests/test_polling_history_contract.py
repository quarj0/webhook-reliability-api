from types import SimpleNamespace

import pytest

from apps.events.go_history import GoHistoryUnavailable, _event_summary


def test_polling_history_normalization_is_exact_and_scope_consistent():
    endpoint = SimpleNamespace(name="Internal ERP", transport="polling")
    event = {
        "id": "11111111-1111-1111-1111-111111111111",
        "endpoint": "22222222-2222-2222-2222-222222222222",
        "event_type": "fixture.event", "replayed_from": None,
        "status": "pending", "attempt_count": 0, "next_attempt_at": None,
        "created_at": "2026-01-01T00:00:00Z", "delivered_at": None,
        "transport": "polling",
        "polling": {
            "position": "9007199254740993", "consumer_groups": 3,
            "polled_groups": 2, "acknowledged_groups": 1, "state": "polled",
        },
    }
    result = _event_summary(event, endpoint)
    assert result["polling"] == event["polling"]
    assert result["status"] == "pending"
    assert result["transport"] == "polling"
    for bad in (
        {"transport": "http"},
        {"status": "delivered"}, {"attempt_count": 1},
        {"polling": {**event["polling"], "state": "acknowledged"}},
        {"polling": {**event["polling"], "consumer_groups": 0}},
        {"polling": {**event["polling"], "position": "-1"}},
        {"polling": {**event["polling"], "token": "not-for-user"}},
    ):
        with pytest.raises(GoHistoryUnavailable):
            _event_summary({**event, **bad}, endpoint)
    with pytest.raises(GoHistoryUnavailable):
        _event_summary(event, SimpleNamespace(name="Other", transport="http"))
