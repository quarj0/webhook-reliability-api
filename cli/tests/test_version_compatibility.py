"""Real local HTTPS tests for the 1.2 compatibility transport and installed CLI.

No customer data, external service, disabled TLS validation or real credential.
Set HOOKSTRIDE_TEST_CLI_EXECUTABLE to run the same wire tests on an installed wheel.
"""
from __future__ import annotations

import json
import os
import ssl
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from hookstride_cli import main as cli

PROJECT = "11111111-1111-4111-8111-111111111111"
DEST = "22222222-2222-4222-8222-222222222222"
EVENT = "33333333-3333-4333-8333-333333333333"
CONTROL = "whrctl_fixture_only_control_token"
KEY = "whrk_fixture_only_delivery_key"
EXPIRES = "2026-12-27T00:00:00Z"


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    root = tmp_path_factory.mktemp("cli-verified-tls")
    cert, key = root / "cert.pem", root / "key.pem"
    subprocess.run([
        "openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
        "-subj", "/CN=127.0.0.1", "-addext", "subjectAltName=IP:127.0.0.1",
        "-addext", "basicConstraints=critical,CA:TRUE", "-keyout", str(key), "-out", str(cert),
    ], check=True, capture_output=True)
    calls: list[dict] = []
    accepted: dict[tuple[str, str], dict] = {}
    mode = {"poll_status": 200, "post_override": None, "poll_override": None}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def reply(self, code, data):
            encoded = data if isinstance(data, bytes) else json.dumps(data).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(encoded)))
            if code == 307:
                # Even a same-origin redirect to the alternate API must not be followed.
                self.send_header("Location", "/api/v1/events/")
            self.end_headers()
            self.wfile.write(encoded)

        def record(self, body=None):
            calls.append({
                "method": self.command, "path": self.path,
                "auth": self.headers.get("Authorization"),
                "key": self.headers.get("Idempotency-Key"),
                "hold": self.headers.get("X-Hookstride-Accept-Held-Events"),
                "body": body,
            })

        def do_GET(self):
            self.record()
            if self.path in ("/health/", "/ready/", "/status/", "/api/v2/health/"):
                assert self.headers.get("Authorization") is None
                self.reply(200, {
                    "/health/": {"status": "ok"}, "/ready/": {"status": "ready"},
                    "/status/": {"status": "operational"},
                    "/api/v2/health/": {"status": "ok", "runtime": "go", "api_version": "v2"},
                }[self.path])
            elif self.path in ("/control/v1/projects/", "/control/v2/projects/"):
                assert self.headers.get("Authorization") == f"Bearer {CONTROL}"
                self.reply(200, [{"id": PROJECT, "name": "Synthetic project"}])
            elif self.path in (f"/control/v1/projects/{PROJECT}/", f"/control/v2/projects/{PROJECT}/"):
                assert self.headers.get("Authorization") == f"Bearer {CONTROL}"
                self.reply(200, {"id": PROJECT, "name": "Synthetic project"})
            elif self.path in (f"/api/v1/events/{EVENT}/", f"/api/v2/events/{EVENT}/"):
                assert self.headers.get("Authorization") == f"Bearer {KEY}"
                if mode["poll_status"] != 200:
                    self.reply(mode["poll_status"], {"detail": "fixture error"})
                elif mode["poll_override"] is not None:
                    self.reply(200, mode["poll_override"])
                else:
                    self.reply(200, {"id": EVENT, "status": "delivered", "attempt_count": 1})
            else:
                self.reply(404, {})

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
            self.record(body)
            if self.path not in ("/api/v1/events/", "/api/v2/events/"):
                self.reply(404, {})
                return
            assert self.headers.get("Authorization") == f"Bearer {KEY}"
            version = self.path.split("/")[2]
            assert self.headers.get("X-Hookstride-Accept-Held-Events") == ("1" if version == "v2" else None)
            idem = self.headers.get("Idempotency-Key")
            assert idem
            if mode["post_override"] is not None:
                code, receipt = mode["post_override"]
                self.reply(code, receipt)
                return
            if idem.startswith("error-"):
                self.reply(int(idem.split("-")[1]), {"detail": "fixture error"})
                return
            cache_key = (version, idem)
            if cache_key in accepted:
                self.reply(200, accepted[cache_key])
                return
            held = idem == "held" or idem == "invalid-held-v1"
            record = {"id": EVENT, "status": "held_for_credits" if held else "pending"}
            if held:
                record["credit_hold_expires_at"] = EXPIRES
            accepted[cache_key] = record
            if idem == "uncertain":
                # Accepted once, but the client loses the response. Do not resubmit implicitly.
                self.close_connection = True
                return
            self.reply(202 if held else 201, record)

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(cert, key)
    httpd.socket = context.wrap_socket(httpd.socket, server_side=True)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"https://127.0.0.1:{httpd.server_port}", cert, calls, accepted, mode
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=2)


def run(server, tmp_path, *args):
    origin, cert, *_ = server
    env = os.environ.copy()
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        env.pop(name, None)
    env.update({
        "SSL_CERT_FILE": str(cert), "NO_PROXY": "127.0.0.1,localhost",
        "HOOKSTRIDE_CONTROL_TOKEN": CONTROL,
        "HOOKSTRIDE_PRODUCTION_API_KEY": KEY, "HOOKSTRIDE_DEV_API_KEY": KEY,
        "HOOKSTRIDE_CONFIG_FILE": str(tmp_path / "settings.json"),
    })
    executable = os.getenv("HOOKSTRIDE_TEST_CLI_EXECUTABLE")
    command = [executable] if executable else [sys.executable, "-m", "hookstride_cli.main"]
    result = subprocess.run([*command, "--api-url", origin, *args], env=env, text=True,
                            capture_output=True, timeout=15)
    assert KEY not in result.stdout + result.stderr
    assert CONTROL not in result.stdout + result.stderr
    return result


@pytest.mark.parametrize(("options", "version"), [
    ([], "v2"), (["--env", "dev"], "v2"),
    (["--env", "production", "--api-version", "v1"], "v1"),
    (["--env", "dev", "--api-version", "v1"], "v1"),
])
def test_selected_version_pins_control_and_public_routes(server, tmp_path, options, version):
    _, _, calls, accepted, _ = server
    calls.clear()
    accepted.clear()
    config = run(server, tmp_path, *options, "--json", "config", "show")
    assert config.returncode == 0, config.stderr
    assert json.loads(config.stdout)["api_version"] == version
    listed = run(server, tmp_path, *options, "--json", "projects", "list")
    assert listed.returncode == 0, listed.stderr
    assert calls[-1]["path"] == f"/control/{version}/projects/"
    assert calls[-1]["auth"] == f"Bearer {CONTROL}"
    sent = run(server, tmp_path, *options, "--project", PROJECT, "--json", "events", "send", DEST,
               "--idempotency-key", "order-42", "--wait")
    assert sent.returncode == 0, sent.stderr
    assert json.loads(sent.stdout)["status"] == "delivered"
    assert [item["path"] for item in calls] == [f"/control/{version}/projects/",
                                                f"/api/{version}/events/",
                                                f"/api/{version}/events/{EVENT}/"]
    assert calls[1]["auth"] == f"Bearer {KEY}"
    assert calls[1]["key"] == "order-42"
    assert calls[1]["hold"] == ("1" if version == "v2" else None)
    assert not Path(tmp_path / "settings.json").exists()


@pytest.mark.parametrize("version", ["v1", "v2"])
@pytest.mark.parametrize("code", [307, 401, 403, 404, 409, 429, 503])
def test_errors_never_trigger_a_cross_version_retry(server, tmp_path, version, code):
    calls = server[2]
    calls.clear()
    result = run(server, tmp_path, "--api-version", version, "--project", PROJECT, "--json",
                 "events", "send", DEST, "--idempotency-key", f"error-{code}")
    assert result.returncode != 0
    assert [(x["method"], x["path"]) for x in calls] == [("POST", f"/api/{version}/events/")]


@pytest.mark.parametrize("version", ["v1", "v2"])
def test_uncertain_submission_preserves_same_key_without_autoretry(server, tmp_path, version):
    _, _, calls, accepted, _ = server
    calls.clear()
    accepted.clear()
    args = ["--api-version", version, "--project", PROJECT, "--json", "events", "send", DEST,
            "--idempotency-key", "uncertain"]
    first = run(server, tmp_path, *args)
    assert first.returncode != 0
    assert "original --idempotency-key" in first.stderr
    assert len(calls) == 1
    assert len(accepted) == 1
    second = run(server, tmp_path, *args)
    assert second.returncode == 0, second.stderr
    assert len(accepted) == 1 and len(calls) == 2
    assert calls[0] == calls[1]


def test_only_v2_accepts_held_receipts(server, tmp_path):
    _, _, calls, accepted, _ = server
    calls.clear()
    accepted.clear()
    args = ["--project", PROJECT, "--json", "events", "send", DEST, "--idempotency-key"]
    result = run(server, tmp_path, "--api-version", "v2", *args, "held")
    assert result.returncode == 0, result.stderr
    receipt = json.loads(result.stdout)
    assert receipt["status"] == "held_for_credits" and receipt["credit_hold_expires_at"] == EXPIRES
    result = run(server, tmp_path, "--api-version", "v1", *args, "invalid-held-v1")
    assert result.returncode != 0 and "Unexpected event acceptance response" in result.stderr
    assert [(x["method"], x["path"]) for x in calls] == [("POST", "/api/v2/events/"), ("POST", "/api/v1/events/")]


@pytest.mark.parametrize("version", ["v1", "v2"])
def test_post_acceptance_poll_failure_keeps_receipt_and_does_not_resend(server, tmp_path, version):
    _, _, calls, accepted, mode = server
    calls.clear()
    accepted.clear()
    mode["poll_status"] = 403
    try:
        result = run(server, tmp_path, "--api-version", version, "--project", PROJECT, "--json",
                     "events", "send", DEST, "--wait")
    finally:
        mode["poll_status"] = 200
    assert result.returncode != 0
    receipt = json.loads(result.stdout)
    assert receipt["accepted"] and receipt["poll_failed"] and receipt["id"] == EVENT
    assert receipt["idempotency_key"] == calls[0]["key"]
    assert [x["method"] for x in calls] == ["POST", "GET"]


def test_status_probes_selected_version_and_never_sends_credentials(server, tmp_path):
    calls = server[2]
    calls.clear()
    v1 = run(server, tmp_path, "--api-version", "v1", "--json", "status")
    assert v1.returncode == 0, v1.stderr
    assert "api_v2" not in json.loads(v1.stdout)
    assert [x["path"] for x in calls] == ["/health/", "/ready/"]
    calls.clear()
    v2 = run(server, tmp_path, "--json", "status", "--pipeline")
    assert v2.returncode == 0, v2.stderr
    assert json.loads(v2.stdout)["api_v2"]["api_version"] == "v2"
    assert [x["path"] for x in calls] == ["/health/", "/ready/", "/api/v2/health/", "/status/"]
    assert all(x["auth"] is None for x in calls)


def test_invalid_version_and_cross_audience_routes_fail_before_transport(monkeypatch):
    monkeypatch.setattr(cli.httpx, "Client", lambda **_kw: pytest.fail("Unexpected transport"))
    for value in ("", "v3", "../v2"):
        with pytest.raises(cli.CLIError, match="Choose --api-version"):
            cli.Session("production", None, PROJECT, True, True, value)
    session = cli.Session("production", None, PROJECT, True, True, "v1")
    with pytest.raises(cli.CLIError, match="selected version"):
        cli._request(session, "/control/v2/projects/")
    with pytest.raises(cli.CLIError, match="delivery API key"):
        cli._request(session, "/api/v1/events/", auth_token=CONTROL)
    with pytest.raises(cli.CLIError, match="Control API token"):
        cli._request(session, "/control/v1/projects/", auth_token=KEY)


def test_v1_payload_file_limit_stays_64_kib(server, tmp_path):
    calls = server[2]
    calls.clear()
    path = tmp_path / "payload.json"
    path.write_text(json.dumps({"large": "x" * 65536}))
    result = run(server, tmp_path, "--api-version", "v1", "--project", PROJECT, "--json", "events", "send", DEST,
                 "--payload-file", str(path))
    assert result.returncode != 0 and "64 KiB" in result.stderr
    assert not calls


@pytest.mark.parametrize("version", ["v1", "v2"])
@pytest.mark.parametrize("malformed", [
    {}, {"status": None}, {"status": []}, {"status": {"private": "status"}},
    {"status": ""}, {"status": "unknown"}, {"status": 123},
])
def test_malformed_initial_2xx_receipt_preserves_generated_key_without_retry(server, tmp_path, version, malformed):
    _, _, calls, _, mode = server
    calls.clear()
    mode["post_override"] = (201, {"id": EVENT, **malformed})
    try:
        result = run(server, tmp_path, "--api-version", version, "--project", PROJECT, "--json",
                     "events", "send", DEST, "--wait")
    finally:
        mode["post_override"] = None
    assert result.returncode == 1
    assert result.stdout == ""
    assert "Unexpected event acceptance response" in result.stderr
    assert len(calls) == 1 and calls[0]["method"] == "POST"
    assert calls[0]["key"] in result.stderr
    assert "identical data" in result.stderr and "Traceback" not in result.stderr


@pytest.mark.parametrize("code,status,deadline", [
    (202, "held_for_credits", None), (202, "held_for_credits", []),
    (202, "held_for_credits", "garbage"), (202, "held_for_credits", "2026-12-27T00:00:00"),
    (202, "held_for_credits", "2026-12-27T25:00:00Z"),
    (202, "held_for_credits", "2026-12-27T00:00:00+00:99"),
    (202, "expired_for_credits", EXPIRES), (201, "held_for_credits", EXPIRES),
    (201, "expired_for_credits", EXPIRES), (202, "pending", EXPIRES),
    (200, "held_for_credits", "2026-12-27T00:00:00"),
])
def test_malformed_held_receipts_fail_closed_without_autoretry(server, tmp_path, code, status, deadline):
    _, _, calls, _, mode = server
    calls.clear()
    mode["post_override"] = (code, {"id": EVENT, "status": status, "credit_hold_expires_at": deadline})
    try:
        result = run(server, tmp_path, "--api-version", "v2", "--project", PROJECT, "--json",
                     "events", "send", DEST, "--idempotency-key", "original-key")
    finally:
        mode["post_override"] = None
    assert result.returncode == 1
    assert result.stdout == "" and "Unexpected event acceptance response" in result.stderr
    assert "original --idempotency-key" in result.stderr and "Traceback" not in result.stderr
    assert len(calls) == 1 and calls[0]["key"] == "original-key"


@pytest.mark.parametrize("deadline", ["2026-12-27T00:00:00.123456789Z", "2026-12-27T00:00:00+00:00"])
def test_duplicate_held_receipt_accepts_actual_aware_timestamp_formats(server, tmp_path, deadline):
    _, _, calls, _, mode = server
    calls.clear()
    mode["post_override"] = (200, {"id": EVENT, "status": "held_for_credits", "credit_hold_expires_at": deadline})
    try:
        result = run(server, tmp_path, "--api-version", "v2", "--project", PROJECT, "--json",
                     "events", "send", DEST)
    finally:
        mode["post_override"] = None
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["credit_hold_expires_at"] == deadline
    assert len(calls) == 1


@pytest.mark.parametrize("poll", [
    {"id": EVENT, "status": []}, {"id": EVENT, "status": {}}, {"id": EVENT},
    {"id": EVENT, "status": "unrecognized"}, {"status": "delivered"},
    {"id": DEST, "status": "delivered"},
    {"id": EVENT, "status": "held_for_credits", "credit_hold_expires_at": "naive"},
    {"id": EVENT, "status": "held_for_credits", "credit_hold_expires_at": "2026-12-28T00:00:00Z"},
])
def test_malformed_poll_never_overwrites_last_verified_held_receipt(server, tmp_path, poll):
    _, _, calls, _, mode = server
    calls.clear()
    mode["post_override"] = (202, {"id": EVENT, "status": "held_for_credits", "credit_hold_expires_at": EXPIRES})
    mode["poll_override"] = poll
    try:
        result = run(server, tmp_path, "--api-version", "v2", "--project", PROJECT, "--json",
                     "events", "send", DEST, "--wait")
    finally:
        mode.update(post_override=None, poll_override=None)
    assert result.returncode == 1 and "Traceback" not in result.stderr
    receipt = json.loads(result.stdout)
    assert receipt["accepted"] and receipt["poll_failed"] and receipt["id"] == EVENT
    assert receipt["status"] == "held_for_credits" and receipt["credit_hold_expires_at"] == EXPIRES
    assert receipt["idempotency_key"] == calls[0]["key"]
    assert [x["method"] for x in calls] == ["POST", "GET"]


@pytest.mark.parametrize("poll", [
    {"id": EVENT, "status": []}, {"id": EVENT, "status": {}},
    {"id": EVENT, "status": "held_for_credits", "credit_hold_expires_at": EXPIRES},
])
def test_v1_malformed_poll_keeps_last_verified_funded_receipt(server, tmp_path, poll):
    _, _, calls, _, mode = server
    calls.clear()
    mode["post_override"] = (201, {"id": EVENT, "status": "pending"})
    mode["poll_override"] = poll
    try:
        result = run(server, tmp_path, "--project", PROJECT, "--json", "events", "send", DEST, "--wait")
    finally:
        mode.update(post_override=None, poll_override=None)
    assert result.returncode == 1 and "Traceback" not in result.stderr
    receipt = json.loads(result.stdout)
    assert receipt["accepted"] and receipt["poll_failed"] and receipt["id"] == EVENT
    assert receipt["status"] == "pending" and "credit_hold_expires_at" not in receipt
    assert receipt["idempotency_key"] == calls[0]["key"]
    assert [x["method"] for x in calls] == ["POST", "GET"]


def test_deep_malformed_2xx_response_keeps_generated_key(server, tmp_path):
    _, _, calls, _, mode = server
    calls.clear()
    raw = b'{"id":"' + EVENT.encode() + b'","status":"pending","nested":' + b'[' * 100_000 + b'0' + b']' * 100_000 + b'}'
    try:
        json.loads(raw)
    except RecursionError:
        pass
    else:
        pytest.skip("This interpreter decodes the deeply nested response without recursion failure")
    mode["post_override"] = (201, raw)
    try:
        result = run(server, tmp_path, "--project", PROJECT, "--json", "events", "send", DEST, "--wait")
    finally:
        mode["post_override"] = None
    assert result.returncode == 1 and result.stdout == ""
    assert len(calls) == 1 and calls[0]["method"] == "POST"
    assert calls[0]["key"] in result.stderr and "Traceback" not in result.stderr


def test_v2_funded_event_cannot_be_reclassified_as_held_by_a_poll(server, tmp_path):
    _, _, calls, _, mode = server
    calls.clear()
    mode["post_override"] = (201, {"id": EVENT, "status": "pending"})
    mode["poll_override"] = {"id": EVENT, "status": "held_for_credits", "credit_hold_expires_at": EXPIRES}
    try:
        result = run(server, tmp_path, "--api-version", "v2", "--project", PROJECT, "--json",
                     "events", "send", DEST, "--wait")
    finally:
        mode.update(post_override=None, poll_override=None)
    assert result.returncode == 1 and "Unexpected credit hold after funded acceptance" in result.stderr
    receipt = json.loads(result.stdout)
    assert receipt["accepted"] and receipt["poll_failed"] and receipt["id"] == EVENT
    assert receipt["status"] == "pending" and receipt["idempotency_key"] == calls[0]["key"]
    assert [x["method"] for x in calls] == ["POST", "GET"]

def test_default_production_payload_limit_is_256_kib(server, tmp_path):
    calls = server[2]
    calls.clear()
    path = tmp_path / "payload.json"
    path.write_text(json.dumps({"large": "x" * 65536}))
    result = run(server, tmp_path, "--project", PROJECT, "--json", "events", "send", DEST,
                 "--payload-file", str(path), "--idempotency-key", "default-v2-large")
    assert result.returncode == 0, result.stderr
    assert [(x["method"], x["path"]) for x in calls] == [("POST", "/api/v2/events/")]
    assert calls[0]["hold"] == "1"
    calls.clear()
    path.write_text(json.dumps({"large": "x" * 262144}))
    result = run(server, tmp_path, "--project", PROJECT, "--json", "events", "send", DEST,
                 "--payload-file", str(path))
    assert result.returncode != 0 and "256 KiB" in result.stderr
    assert not calls
