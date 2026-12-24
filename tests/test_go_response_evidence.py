from types import SimpleNamespace
from uuid import uuid4

import pytest

from apps.events.go_history import _event_detail
from apps.events.response_evidence import safe_go_response_evidence


@pytest.mark.parametrize(
    ("state", "body", "expected_body"),
    [
        ("empty", "", ""),
        ("redacted", "", ""),
        ("over_budget", "", ""),
        ("invalid_json", "", ""),
        ("unreadable", "", ""),
        ("unsupported_content", "", ""),
        ("safe_text", "ok", "ok"),
        (
            "redacted_json",
            '{"status": "failed", "code": 429, "message": "[REDACTED]", "retryable": true}',
            '{"code":429,"message":"[REDACTED]","retryable":true,"status":"failed"}',
        ),
    ],
)
def test_only_safe_bounded_go_response_evidence_is_displayed(state, body, expected_body):
    assert safe_go_response_evidence(
        {"response_body_state": state, "response_body": body, "status_code": 200}
    ) == (expected_body, state)


@pytest.mark.parametrize(
    "attempt",
    [
        {},
        {"response_body": "", "status_code": 200},
        {"response_body": "private", "status_code": 200},
        {"response_body_state": "safe_text", "response_body": "receiver-secret"},
        {
            "response_body_state": "redacted_json",
            "response_body": '{"message":"private"}',
            "status_code": 200,
        },
        {
            "response_body_state": "redacted_json",
            "response_body": '{"token":"ok"}',
            "status_code": 200,
        },
        {
            "response_body_state": "redacted_json",
            "response_body": '{"ok": true,"ok":false}',
            "status_code": 200,
        },
        {
            "response_body_state": "redacted_json",
            "response_body": '{"status":200.1}',
            "status_code": 200,
        },
        {
            "response_body_state": "redacted_json",
            "response_body": '{"status":true}',
            "status_code": 200,
        },
        {
            "response_body_state": "redacted_json",
            "response_body": '{"status": ["ok"]}',
            "status_code": 200,
        },
        {
            "response_body_state": "redacted_json",
            "response_body": '{"code":200}',
            "status_code": None,
        },
        {"response_body_state": "empty", "response_body": "private", "status_code": 200},
        {"response_body_state": "unknown", "response_body": "", "status_code": 200},
        {"response_body_state": "safe_text", "response_body": "x" * 513, "status_code": 200},
    ],
)
def test_malformed_or_mixed_version_receipts_never_expose_body_or_fabricate_status(attempt):
    assert safe_go_response_evidence(attempt) == ("", None)


def test_go_detail_preserves_real_http_evidence_and_does_not_capture_raw_response():
    event_id, endpoint_id = (str(uuid4()) for _ in range(2))
    supplied = {
        "id": event_id,
        "endpoint": endpoint_id,
        "replayed_from": None,
        "event_type": "order.paid",
        "status": "delivered",
        "attempt_count": 2,
        "created_at": "2026-12-24T07:00:00Z",
        "delivered_at": "2026-12-24T07:00:10Z",
        "next_attempt_at": None,
        "payload": {"api_key": "fixture", "value": 20},
        "attempts": [
            {
                "attempt_number": 2,
                "status_code": 200,
                "duration_ms": 40,
                "receiver_response_ms": 39,
                "internal_pre_dispatch_ms": 1,
                "created_at": "2026-12-24T07:00:10Z",
                "response_body_state": "redacted_json",
                "response_body": '{"status":"success","message":"[REDACTED]"}',
            },
            {
                "attempt_number": 1,
                "status_code": 429,
                "duration_ms": 30,
                "receiver_response_ms": 29,
                "internal_pre_dispatch_ms": 1,
                "created_at": "2026-12-24T07:00:00Z",
                "response_body": "raw legacy private receiver value",
            },
        ],
    }
    endpoint = SimpleNamespace(name="Receiver", url="https://example.test/hook", transport="http")
    data = _event_detail(supplied, endpoint)
    attempts = data["attempts"]
    assert attempts[0]["response_body_state"] == "redacted_json"
    assert attempts[0]["response_body"] == '{"message":"[REDACTED]","status":"success"}'
    assert attempts[0]["status_code"] == 200
    assert attempts[1]["response_body"] == ""
    assert attempts[1]["response_body_state"] is None
    assert attempts[1]["status_code"] == 429
    assert data["payload"] == {"api_key": "[REDACTED]", "value": 20}
