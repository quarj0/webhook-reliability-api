"""Offline tests for sending real delivery events from the CLI."""
from __future__ import annotations

import json
import uuid

import httpx
import pytest
from typer.testing import CliRunner

from hookstride_cli import main as cli

runner = CliRunner()
PROJECT = str(uuid.UUID("11111111-1111-4111-8111-111111111111"))
DESTINATION = str(uuid.UUID("22222222-2222-4222-8222-222222222222"))
EVENT = str(uuid.UUID("33333333-3333-4333-8333-333333333333"))
KEY = "whrk_test_project_api_key_not_real"


def setup(monkeypatch, tmp_path):
    monkeypatch.setenv("HOOKSTRIDE_PRODUCTION_API_KEY", KEY)
    monkeypatch.setenv("HOOKSTRIDE_CONFIG_FILE", str(tmp_path / "config.json"))
    monkeypatch.delenv("HOOKSTRIDE_CONTROL_TOKEN", raising=False)


def test_send_uses_delivery_key_not_control_token(monkeypatch, tmp_path):
    setup(monkeypatch, tmp_path)
    requests = []

    def fake_request(session, path, **kwargs):
        requests.append((session.environment, path, kwargs))
        return {"id": EVENT, "status": "pending"}

    monkeypatch.setattr(cli, "_request", fake_request)
    result = runner.invoke(cli.app, ["--api-version", "v2", "--project", PROJECT, "events", "send", DESTINATION])
    assert result.exit_code == 0, result.output
    generated_key = requests[0][2]["submission_key"]
    assert uuid.UUID(hex=generated_key).hex == generated_key
    assert requests == [("production", "/api/v2/events/", {
        "method": "POST",
        "json_body": {
            "endpoint": DESTINATION,
            "event_type": "webhook.test",
            "payload": {"message": "Hookstride CLI delivery test", "source": "cli"},
        },
        "auth_token": KEY,
        "submission_key": generated_key,
    })]
    assert EVENT in result.output
    assert KEY not in result.output
    assert not (tmp_path / "config.json").exists()


def test_wait_polls_until_delivered_and_json_output(monkeypatch, tmp_path):
    setup(monkeypatch, tmp_path)
    calls = []

    def fake_request(_session, path, **kwargs):
        calls.append(path)
        if path == "/api/v2/events/":
            return {"id": EVENT, "status": "pending"}
        if len(calls) == 2:
            return {"id": EVENT, "status": "delivering"}
        return {"id": EVENT, "status": "delivered", "attempt_count": 1}

    monkeypatch.setattr(cli, "_request", fake_request)
    monkeypatch.setattr(cli.time, "sleep", lambda _seconds: None)
    result = runner.invoke(cli.app, ["--api-version", "v2", "--project", PROJECT, "--json", "events", "send",
                                    DESTINATION, "--wait"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == {"id": EVENT, "status": "delivered", "attempt_count": 1}
    assert calls == ["/api/v2/events/", f"/api/v2/events/{EVENT}/", f"/api/v2/events/{EVENT}/"]


def test_failed_delivery_returns_failure_and_http_status(monkeypatch, tmp_path):
    setup(monkeypatch, tmp_path)

    def fake_request(_session, path, **_kw):
        return ({"id": EVENT, "status": "pending"} if path.endswith("/events/")
                else {"id": EVENT, "status": "failed", "last_error": "Destination returned HTTP 401.",
                      "attempts": [{"attempt_number": 1, "status_code": 401}]})

    monkeypatch.setattr(cli, "_request", fake_request)
    result = runner.invoke(cli.app, ["--api-version", "v2", "--project", PROJECT, "events", "send",
                                    DESTINATION, "--wait"])
    assert result.exit_code != 0
    assert "HTTP 401" in result.output
    assert "failed" in result.output.lower()


def test_invalid_payload_and_destination_refuse_network(monkeypatch, tmp_path):
    setup(monkeypatch, tmp_path)
    called = []
    monkeypatch.setattr(cli, "_request", lambda *a, **kw: called.append((a, kw)))
    filename = tmp_path / "payload.json"
    for value in ("not json", "[1, 2]"):
        filename.write_text(value)
        result = runner.invoke(cli.app, ["--api-version", "v2", "--project", PROJECT, "events", "send",
                                        DESTINATION, "--payload-file", str(filename)])
        assert result.exit_code != 0
    result = runner.invoke(cli.app, ["--api-version", "v2", "--project", PROJECT, "events", "send",
                                    "bad-id", "--wait"])
    assert result.exit_code != 0
    assert called == []


def test_payload_file_and_custom_type(monkeypatch, tmp_path):
    setup(monkeypatch, tmp_path)
    payload = tmp_path / "data.json"
    payload.write_text('{"source":"product-hunt","message":"test"}')
    seen = []

    def fake_request(_session, _path, **kw):
        seen.append(kw)
        return {"id": EVENT, "status": "pending"}

    monkeypatch.setattr(cli, "_request", fake_request)
    result = runner.invoke(cli.app, ["--api-version", "v2", "--project", PROJECT, "events", "send",
                                    DESTINATION, "--type", "demo.delivery",
                                    "--payload-file", str(payload)])
    assert result.exit_code == 0, result.output
    assert seen[0]["json_body"]["payload"] == {"source": "product-hunt", "message": "test"}
    assert seen[0]["json_body"]["event_type"] == "demo.delivery"


def test_delivery_key_is_sent_only_as_bearer_header(monkeypatch):
    original = httpx.Client
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(201, json={"id": EVENT, "status": "pending"})

    monkeypatch.setattr(cli.httpx, "Client",
                        lambda **kwargs: original(transport=httpx.MockTransport(handler), **kwargs))
    session = cli.Session("production", None, PROJECT, True, True, "v2")
    response = cli._request(session, "/api/v2/events/", method="POST",
                            json_body={"endpoint": DESTINATION, "event_type": "webhook.test",
                                       "payload": {}}, auth_token=KEY)
    assert response["id"] == EVENT
    request = requests[0]
    assert request.method == "POST"
    assert request.headers["Authorization"] == f"Bearer {KEY}"
    assert KEY not in str(request.url)
    assert KEY not in request.content.decode("utf8")


def test_dev_api_key_is_not_sent_to_production(monkeypatch, tmp_path):
    setup(monkeypatch, tmp_path)
    monkeypatch.delenv("HOOKSTRIDE_PRODUCTION_API_KEY")
    monkeypatch.setenv("HOOKSTRIDE_DEV_API_KEY", "whrk_dev_key_should_not_leak")
    monkeypatch.setattr(cli.getpass, "getpass", lambda _prompt: (_ for _ in ()).throw(EOFError()))
    called = []
    monkeypatch.setattr(cli, "_request", lambda *a, **kw: called.append(a))
    result = runner.invoke(cli.app, ["--api-version", "v2", "--env", "production", "--project", PROJECT,
                                    "events", "send", DESTINATION])
    assert result.exit_code != 0
    assert not called
    assert "whrk_dev_key_should_not_leak" not in result.output


def test_401_delivery_auth_error_does_not_reveal_key(monkeypatch):
    original = httpx.Client

    def handler(_request):
        return httpx.Response(401, json={"detail": KEY})

    monkeypatch.setattr(cli.httpx, "Client",
                        lambda **kwargs: original(transport=httpx.MockTransport(handler), **kwargs))
    session = cli.Session("production", None, PROJECT, False, True, "v2")
    try:
        cli._request(session, "/api/v2/events/", method="POST",
                     json_body={"endpoint": DESTINATION}, auth_token=KEY)
    except cli.CLIError as exc:
        assert "Delivery API key rejected" in str(exc)
        assert KEY not in str(exc)
    else:
        raise AssertionError("Expected authentication failure")


def test_credit_hold_negotiation_http_202(monkeypatch, tmp_path):
    setup(monkeypatch, tmp_path)
    original = httpx.Client
    calls = []
    expires_at = "2026-12-22T12:00:00Z"

    def handler(request):
        calls.append(request)
        assert request.headers["Idempotency-Key"] == "order-42"
        assert request.headers["X-Hookstride-Accept-Held-Events"] == "1"
        return httpx.Response(202, json={"id": EVENT, "status": "held_for_credits",
                                         "credit_hold_expires_at": expires_at})

    monkeypatch.setattr(cli.httpx, "Client",
                        lambda **kwargs: original(transport=httpx.MockTransport(handler), **kwargs))
    result = runner.invoke(cli.app, ["--api-version", "v2", "--project", PROJECT, "--json", "events", "send",
                                    DESTINATION, "--idempotency-key", "order-42"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == {"id": EVENT, "status": "held_for_credits",
                                        "attempt_count": None, "credit_hold_expires_at": expires_at}
    assert len(calls) == 1


def test_hold_expiry_is_terminal_and_never_resends(monkeypatch, tmp_path):
    setup(monkeypatch, tmp_path)
    calls = []

    def fake_request(_session, path, **kwargs):
        calls.append(path)
        return {"id": EVENT, "status": "held_for_credits" if len(calls) == 1 else "expired_for_credits",
                "credit_hold_expires_at": "2026-12-22T12:00:00Z"}

    monkeypatch.setattr(cli, "_request", fake_request)
    result = runner.invoke(cli.app, ["--api-version", "v2", "--project", PROJECT, "events", "send", DESTINATION, "--wait"])
    assert result.exit_code != 0
    assert "not delivered or charged" in str(result.exception)
    assert calls == ["/api/v2/events/", f"/api/v2/events/{EVENT}/"]


def test_uncertain_submission_reports_generated_retry_key(monkeypatch, tmp_path):
    setup(monkeypatch, tmp_path)
    calls = []

    def fake_request(_session, _path, **kwargs):
        calls.append(kwargs["submission_key"])
        raise cli.CLIError("Unable to reach the Hookstride API.")

    monkeypatch.setattr(cli, "_request", fake_request)
    result = runner.invoke(cli.app, ["--api-version", "v2", "--project", PROJECT, "events", "send", DESTINATION])
    assert result.exit_code != 0
    assert calls[0] in str(result.exception) and "identical data" in str(result.exception)
    invalid = runner.invoke(cli.app, ["--api-version", "v2", "--project", PROJECT, "events", "send", DESTINATION,
                                     "--idempotency-key", "invalid key"])
    assert invalid.exit_code != 0
    assert len(calls) == 1


def test_write_only_after_held_acceptance_preserves_receipt(monkeypatch, tmp_path):
    setup(monkeypatch, tmp_path)
    original = httpx.Client
    requests = []
    expires_at = "2026-12-22T12:00:00Z"

    def fixture(request):
        requests.append(request)
        if request.method == "POST":
            return httpx.Response(202, json={
                "id": EVENT, "status": "held_for_credits", "credit_hold_expires_at": expires_at,
            })
        return httpx.Response(401, json={"detail": "events:read not granted"})

    monkeypatch.setattr(cli.httpx, "Client",
                        lambda **kwargs: original(transport=httpx.MockTransport(fixture), **kwargs))
    result = runner.invoke(cli.app, ["--api-version", "v2", "--project", PROJECT, "--json", "events",
                                    "send", DESTINATION, "--wait"])
    assert [r.method for r in requests] == ["POST", "GET"]
    assert result.exit_code != 0
    retry_key = requests[0].headers["Idempotency-Key"]
    assert json.loads(result.stdout) == {
        "id": EVENT, "status": "held_for_credits", "attempt_count": None,
        "credit_hold_expires_at": expires_at, "idempotency_key": retry_key,
        "poll_failed": True, "accepted": True,
    }
    assert EVENT in str(result.exception)
    assert retry_key in str(result.exception)
    assert KEY not in str(result.exception)


def test_funded_poll_timeout_preserves_last_verified_status_and_key(monkeypatch, tmp_path):
    setup(monkeypatch, tmp_path)
    requests = []

    def fake_request(_session, path, **kwargs):
        requests.append((path, kwargs))
        return {"id": EVENT, "status": "pending"} if len(requests) == 1 else {
            "id": EVENT, "status": "delivering", "attempt_count": 1,
        }

    monkeypatch.setattr(cli, "_request", fake_request)
    times = iter([0.0, 121.0])
    monkeypatch.setattr(cli.time, "monotonic", lambda: next(times))
    result = runner.invoke(cli.app, ["--api-version", "v2", "--project", PROJECT, "--json", "events", "send",
                                    DESTINATION, "--wait"])
    assert result.exit_code != 0
    assert [path for path, _ in requests] == ["/api/v2/events/", f"/api/v2/events/{EVENT}/"]
    assert json.loads(result.stdout) == {
        "id": EVENT, "status": "delivering", "timed_out": True, "accepted": True,
        "idempotency_key": requests[0][1]["submission_key"],
    }


def test_bad_creation_uuid_preserves_recovery_hint_without_polling(monkeypatch, tmp_path):
    setup(monkeypatch, tmp_path)
    requests = []

    def fake_request(_session, path, **kwargs):
        requests.append((path, kwargs))
        return {"id": "unverified-response-id", "status": "pending"}

    monkeypatch.setattr(cli, "_request", fake_request)
    result = runner.invoke(cli.app, ["--api-version", "v2", "--project", PROJECT, "--json", "events", "send",
                                    DESTINATION, "--wait"])
    assert result.exit_code != 0
    assert len(requests) == 1
    assert requests[0][1]["submission_key"] in str(result.exception)
    assert result.stdout == ""
    assert "unverified-response-id" not in str(result.exception)

@pytest.mark.parametrize("size", [64 * 1024 + 1, 256 * 1024])
def test_v2_event_file_accepts_larger_payloads_within_api_ceiling(monkeypatch, tmp_path, size):
    setup(monkeypatch, tmp_path)
    path = tmp_path / "data.json"
    raw = b'{"data":"' + b"x" * (size - len(b'{"data":""}')) + b'"}'
    path.write_bytes(raw)
    assert len(raw) == size
    calls = []
    original = httpx.Client

    def handler(request):
        calls.append(request)
        assert request.url.path == "/api/v2/events/"
        assert json.loads(request.content)["payload"] == json.loads(raw)
        return httpx.Response(201, json={"id": EVENT, "status": "pending"})

    monkeypatch.setattr(cli.httpx, "Client",
                        lambda **kwargs: original(transport=httpx.MockTransport(handler), **kwargs))
    result = runner.invoke(cli.app, ["--api-version", "v2", "--project", PROJECT, "events", "send", DESTINATION,
                                    "--payload-file", str(path)])
    assert result.exit_code == 0, result.output
    assert len(calls) == 1


@pytest.mark.parametrize("raw", [
    b'{"data":"' + b"x" * (256 * 1024 + 1) + b'"}',
    b'{"data":NaN}',
    b'{"data":Infinity}',
    b'{"data":"\\ud800"}',
])
def test_invalid_or_oversized_v2_payload_never_reaches_transport(monkeypatch, tmp_path, raw):
    setup(monkeypatch, tmp_path)
    path = tmp_path / "data.json"
    path.write_bytes(raw)
    monkeypatch.setattr(cli.httpx, "Client", lambda **_kw: pytest.fail("Unexpected network request"))
    result = runner.invoke(cli.app, ["--api-version", "v2", "--project", PROJECT, "events", "send", DESTINATION,
                                    "--payload-file", str(path)])
    assert result.exit_code != 0


def test_json_decoder_recursion_error_keeps_retry_hint(monkeypatch, tmp_path):
    setup(monkeypatch, tmp_path)
    original = httpx.Client
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(201, json={"id": EVENT, "status": "pending"})

    def malformed(*_args, **_kwargs):
        raise RecursionError("fixture decoder limit")

    monkeypatch.setattr(httpx.Response, "json", malformed)
    monkeypatch.setattr(cli.httpx, "Client",
                        lambda **kwargs: original(transport=httpx.MockTransport(handler), **kwargs))
    result = runner.invoke(cli.app, ["--project", PROJECT, "--json", "events", "send", DESTINATION])
    assert result.exit_code != 0 and len(requests) == 1
    assert requests[0].headers["Idempotency-Key"] in str(result.exception)
    assert "fixture decoder limit" not in str(result.exception)
