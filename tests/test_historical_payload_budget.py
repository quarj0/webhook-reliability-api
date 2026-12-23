from types import SimpleNamespace
from uuid import uuid4

import pytest

from apps.events.go_dashboard_replay import _receipt
from apps.events.go_history import GoHistoryUnavailable, _decode_history_json, _event_detail


def test_history_decoder_marks_unrepresentable_numbers_without_fabricating_payload():
    giant = "9" * 5000
    for number in (giant, "1e4000", "-1e-4000"):
        record = _decode_history_json(
            ('{"id":"fixture","payload":{"number":' + number
             + '},"payload_preview":{"number":' + number + "}}").encode(),
        )
        assert record == {
            "id": "fixture",
            "payload_available": False,
            "payload_unavailable_reason": "unsupported_numeric_representation",
        }
    assert _decode_history_json(b'{"payload":{"number":42,"zero":0.0,"tiny":1e-20}}') == {
        "payload": {"number": 42, "zero": 0.0, "tiny": 1e-20},
    }
    with pytest.raises(GoHistoryUnavailable):
        _decode_history_json(('{"attempt_count":' + giant + "}").encode())


def test_history_details_do_not_replace_unavailable_payload_with_null():
    event = {
        "id": str(uuid4()), "endpoint": str(uuid4()), "replayed_from": None,
        "event_type": "fixture.event", "status": "failed", "attempt_count": 0,
        "next_attempt_at": None, "created_at": "2026-12-23T00:00:00Z",
        "delivered_at": None, "attempts": [], "last_error": "stored_payload_budget",
        "payload_available": False, "payload_unavailable_reason": "stored_payload_budget",
    }
    endpoint = SimpleNamespace(name="Receiver", url="https://example.test/hook", transport="http")
    result = _event_detail(event, endpoint)
    assert "payload" not in result
    assert result["payload_available"] is False
    assert result["payload_unavailable_reason"] == "stored_payload_budget"
    assert result["id"] == event["id"]
    with pytest.raises(GoHistoryUnavailable):
        _event_detail({**event, "payload": None}, endpoint)
    with pytest.raises(GoHistoryUnavailable):
        _event_detail({**event, "payload_unavailable_reason": []}, endpoint)


def test_bulk_replay_receipt_keeps_definitive_historical_payload_conflict():
    source = str(uuid4())
    assert _receipt({
        "source_event_id": source, "status": 409, "code": "STORED_PAYLOAD_UNAVAILABLE",
    }, source) == {"source_id": source, "status": 409, "code": "STORED_PAYLOAD_UNAVAILABLE"}
