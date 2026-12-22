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
            "observed_network_path": "egress_proxy", "observed_tls_peer": "receiver",
            "observed_connection_reused": False,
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
    assert attempt["observed_network_path"] == "egress_proxy"
    assert attempt["observed_tls_peer"] == "receiver"
    assert attempt["observed_connection_reused"] is False
    for key in ("observed_network_path", "observed_tls_peer", "observed_connection_reused"):
        supplied["attempts"][0][key] = "unexpected fixture value"
    invalid = _event_detail(supplied, endpoint)["attempts"][0]
    for key in ("observed_network_path", "observed_tls_peer", "observed_connection_reused"):
        assert invalid[key] is None
        supplied["attempts"][0].pop(key)
    historic = _event_detail(supplied, endpoint)["attempts"][0]
    assert historic["observed_network_path"] is None
    assert historic["observed_tls_peer"] is None
    assert historic["observed_connection_reused"] is None
    assert attempt["request_signing_protocol"] == "hookstride_hmac"
    assert data["payload"]["api_key"] == "[REDACTED]"
    assert "fixture" not in data["payload_preview"]
    assert "[REDACTED]" in data["payload_preview"] and "order.received" in data["payload_preview"]
    assert safe_payload_preview({"large": "x" * 5000}) is None
    assert len(safe_payload_preview({"visible": "x" * 500})) <= 321
    supplied["status"] = "expired_for_credits"
    assert _event_summary(supplied, endpoint)["payload_preview"] is None
