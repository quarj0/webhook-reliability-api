from types import SimpleNamespace
from uuid import uuid4

from apps.events.go_history import _event_detail, _event_summary
from apps.webhooks.log_redaction import safe_payload_preview


def test_observed_http_evidence_redacts_credential_values_and_preserves_unknowns():
    event_id, endpoint_id, source_id, receipt = (str(uuid4()) for _ in range(4))
    supplied = {
        "id": event_id,
        "endpoint": endpoint_id,
        "source_id": source_id,
        "replayed_from": None,
        "event_type": "order.paid",
        "idempotency_key": "inbound:" + receipt,
        "status": "delivered",
        "attempt_count": 1,
        "created_at": "2026-12-22T12:00:00Z",
        "delivered_at": "2026-12-22T12:00:01Z",
        "next_attempt_at": None,
        "payload": {"api_key": "fixture"},
        "payload_preview": {"api_key": "fixture", "name": "order.received"},
        "last_http_status": 200,
        "last_receiver_response_ms": 230.5,
        "attempts": [{
            "attempt_number": 1, "status_code": 200, "duration_ms": 240.25,
            "receiver_response_ms": 230.5, "internal_pre_dispatch_ms": 1,
            "created_at": "2026-12-22T12:00:01Z",
            "request_signing_protocol": "hookstride_hmac",
            "request_headers": {
                "Authorization": "Bearer fixture-secret", "X-Webhook-Id": event_id,
            },
            "response_headers": {"Content-Type": "application/json", "Set-Cookie": "secret"},
            "observed_dns_ms": None, "observed_connect_ms": 2.5, "observed_tls_ms": 17.3,
        }],
    }
    endpoint = SimpleNamespace(name="Receiver", url="https://example.test/hook", transport="http")
    source = SimpleNamespace(name="Incoming", provider="custom")
    data = _event_detail(supplied, endpoint, {source_id: source})
    assert data["last_http_status"] == 200
    assert data["last_receiver_response_ms"] == 230.5
    assert data["idempotency_key"] == "inbound:" + receipt
    assert data["inbound"] == {
        "source_id": source_id, "source_name": "Incoming", "provider": "custom",
        "message_id": receipt,
    }
    attempt = data["attempts"][0]
    assert attempt["request_headers"]["Authorization"] == "[REDACTED]"
    assert attempt["response_headers"]["Set-Cookie"] == "[REDACTED]"
    assert attempt["observed_dns_ms"] is None
    assert attempt["observed_tls_ms"] == 17.3
    assert attempt["request_signing_protocol"] == "hookstride_hmac"
    assert data["payload"]["api_key"] == "[REDACTED]"
    assert "fixture" not in data["payload_preview"]
    assert "[REDACTED]" in data["payload_preview"] and "order.received" in data["payload_preview"]
    assert safe_payload_preview({"large": "x" * 5000}) is None
    assert len(safe_payload_preview({"visible": "x" * 500})) <= 321
    supplied["status"] = "expired_for_credits"
    assert _event_summary(supplied, endpoint)["payload_preview"] is None


def test_inbound_receipt_evidence_requires_exact_link_and_preserves_unknown_history():
    source_id, receipt_id, destination_id, event_id = (str(uuid4()) for _ in range(4))
    event = {
        "id": event_id, "endpoint": destination_id, "source_id": source_id,
        "event_type": "order.paid", "status": "pending", "replayed_from": None,
        "idempotency_key": "inbound:" + receipt_id, "attempt_count": 0,
        "created_at": "2026-12-22T12:00:00Z", "delivered_at": None,
        "next_attempt_at": None, "payload": {}, "attempts": [],
    }
    endpoint = SimpleNamespace(name="Receiver", url="https://example.test", transport="http")
    source = SimpleNamespace(name="Renamed source", provider="shopify")
    receipt = {
        "id": receipt_id, "source_id": source_id, "route_count": 2,
        "received_at": "2026-12-22T13:00:00+01:00",
        "verified_provider": "custom", "verification_scheme": "timestamp_hmac_sha256",
        "foreign_secret": "not-for-dashboard", "external_id": "not-for-dashboard",
    }

    def inspect(value):
        return _event_detail({**event, "inbound_receipt": value}, endpoint, {source_id: source})[
            "inbound"
        ]

    actual = inspect(receipt)
    assert actual == {
        "source_id": source_id, "source_name": "Renamed source", "provider": "shopify",
        "message_id": receipt_id, "receipt_recorded": True,
        "received_at": "2026-12-22T12:00:00+00:00",
        "route_count": 2, "verified_provider": "custom",
        "verification_scheme": "timestamp_hmac_sha256",
    }
    for mismatched in (
        None, {**receipt, "id": str(uuid4())}, {**receipt, "source_id": str(uuid4())},
        {**receipt, "route_count": False}, {**receipt, "route_count": 0},
    ):
        assert "receipt_recorded" not in inspect(mismatched)
        assert "received_at" not in inspect(mismatched)
    historic = inspect({
        **receipt, "received_at": None, "verified_provider": None,
        "verification_scheme": None,
    })
    assert historic["receipt_recorded"] and historic["route_count"] == 2
    assert historic["received_at"] is historic["verification_scheme"] is None
    malformed = inspect({
        **receipt, "received_at": "2026-12-22T12:00:00",
        "verified_provider": "contains secret", "verification_scheme": "not-real",
    })
    assert malformed["received_at"] is None
    assert malformed["verified_provider"] is malformed["verification_scheme"] is None
