"""mTLS readiness checks require exact positive and negative evidence."""

import ssl

import pytest

from scripts.ops import mtls_staging_edge_probe as probe


def test_exact_probe_contract(monkeypatch):
    token = "whmtls_" + "a" * 64
    calls = []
    health = []

    def call(ctx, value):
        calls.append((ctx, value))
        if ctx in ("untrusted", "missing"):
            exc = ssl.SSLError("certificate required")
            exc.reason = "TLSV13_ALERT_CERTIFICATE_REQUIRED"
            raise exc
        if ctx == "correct" and value == token:
            return 400, {"detail": probe.PARSE_ERROR}
        return 401, {"detail": "invalid API key"}

    monkeypatch.setattr(probe, "call", call)
    monkeypatch.setattr(probe, "ordinary_health", lambda: health.append(True))
    probe.verify(token, "correct", "trusted-wrong", "untrusted", "missing")
    assert [name for name, _ in calls] == [
        "correct", "correct", "trusted-wrong", "untrusted", "missing",
    ]
    assert calls[0][1] == calls[2][1] == token
    assert all(calls[i][1] != token for i in (1, 3, 4))
    assert health == [True]


@pytest.mark.parametrize("status", [200, 201, 202, 401, 403, 404, 503])
def test_non_parse_response_cannot_pass(monkeypatch, status):
    monkeypatch.setattr(probe, "call", lambda *_: (status, {"detail": probe.PARSE_ERROR}))
    with pytest.raises(probe.ProbeFailure):
        probe.verify("whmtls_" + "a" * 64, None, None, None, None)


def test_untrusted_server_is_not_evidence_of_client_gate(monkeypatch):
    def wrong_server(*_):
        raise ssl.SSLCertVerificationError("server identity failed")

    monkeypatch.setattr(probe, "call", wrong_server)
    with pytest.raises(probe.ProbeFailure):
        probe.require_tls_denial(None, "invalid")


def test_http_rejection_is_not_tls_gate(monkeypatch):
    monkeypatch.setattr(probe, "call", lambda *_: (401, {"detail": "invalid API key"}))
    with pytest.raises(probe.ProbeFailure):
        probe.require_tls_denial(None, "invalid")


def test_attestation_requires_real_instance_from_authenticated_parser(monkeypatch):
    token = "whmtls_" + "a" * 64
    instance = "b" * 64

    def call(ctx, value, *, witness=False):
        if ctx == "correct" and value == token:
            assert witness
            return 400, {"detail": probe.PARSE_ERROR}, instance
        return 401, {"detail": "invalid API key"}

    monkeypatch.setattr(probe, "call", call)
    monkeypatch.setattr(probe, "ordinary_health", lambda: None)
    monkeypatch.setattr(probe, "require_tls_denial", lambda *_: None)
    assert probe.verify(
        token, "correct", "trusted-wrong", "untrusted", "missing", attest=True
    ) == instance

    monkeypatch.setattr(probe, "call", lambda *_, **kw: (400, {"detail": probe.PARSE_ERROR}))
    with pytest.raises(probe.ProbeFailure):
        probe.verify(token, "correct", "trusted-wrong", "untrusted", "missing", attest=True)
