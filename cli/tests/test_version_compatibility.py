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
    mode = {"poll_status": 200}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def reply(self, code, data):
            encoded = json.dumps(data).encode()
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
    ([], "v1"), (["--env", "dev"], "v2"),
    (["--env", "production", "--api-version", "v2"], "v2"),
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
    v1 = run(server, tmp_path, "--json", "status")
    assert v1.returncode == 0, v1.stderr
    assert "api_v2" not in json.loads(v1.stdout)
    assert [x["path"] for x in calls] == ["/health/", "/ready/"]
    calls.clear()
    v2 = run(server, tmp_path, "--env", "dev", "--json", "status", "--pipeline")
    assert v2.returncode == 0, v2.stderr
    assert json.loads(v2.stdout)["api_v2"]["api_version"] == "v2"
    assert [x["path"] for x in calls] == ["/health/", "/ready/", "/api/v2/health/", "/status/"]
    assert all(x["auth"] is None for x in calls)


def test_invalid_version_and_cross_audience_routes_fail_before_transport(monkeypatch):
    monkeypatch.setattr(cli.httpx, "Client", lambda **_kw: pytest.fail("Unexpected transport"))
    for value in ("", "v3", "../v2"):
        with pytest.raises(cli.CLIError, match="Choose --api-version"):
            cli.Session("production", None, PROJECT, True, True, value)
    session = cli.Session("production", None, PROJECT, True, True)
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
    result = run(server, tmp_path, "--project", PROJECT, "--json", "events", "send", DEST,
                 "--payload-file", str(path))
    assert result.returncode != 0 and "64 KiB" in result.stderr
    assert not calls
