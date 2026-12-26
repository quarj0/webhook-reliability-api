"""Mock-network listener coverage; never send to production or public receivers."""

import json
import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from typer.testing import CliRunner

from hookstride_cli import listen
from hookstride_cli import main as cli
from hookstride_cli.console import HookstrideConsole, _history_safe

PROJECT, SOURCE, SESSION, EVENT = [str(uuid.uuid4()) for _ in range(4)]
TOKEN = "whrctl_test_never_log_this"


def event(**changes):
    return {
        "event": {
            "id": EVENT,
            "source_id": SOURCE,
            "type": "test.created",
            "received_at": "2026-11-09T00:00:00Z",
            "data": {"secret": "payload-secret"},
            **changes,
        },
        "attempt": 1,
    }


def listener(
    monkeypatch,
    *,
    receiver_handler=None,
    ack_failures=0,
    poll_failures=0,
    events=None,
    stop_after=2,
    api_version="v2",
):
    factory = httpx.Client
    calls, reports, options = [], [], []
    counts = {"poll": 0, "ack": 0, "receiver": 0, "revoke": 0}

    def remote(request):
        calls.append(request)
        assert request.headers["authorization"] == "Bearer " + TOKEN
        assert request.url.host == "api.example.test"
        assert request.url.path.startswith(f"/control/{api_version}/projects/{PROJECT}/local-sessions/")
        if request.url.path.endswith("/revoke/"):
            counts["revoke"] += 1
            return httpx.Response(200, json={"revoked": True})
        if request.url.path.endswith("/ack/"):
            counts["ack"] += 1
            if counts["ack"] <= ack_failures:
                raise httpx.ReadTimeout("secret error " + TOKEN)
            return httpx.Response(200, json={"acknowledged": True})
        if request.url.path.endswith("/poll/"):
            assert json.loads(request.content) == {"wait_seconds": 0}
            counts["poll"] += 1
            if counts["poll"] > stop_after:
                raise KeyboardInterrupt
            if counts["poll"] <= poll_failures:
                raise httpx.ConnectError("private network " + TOKEN)
            return httpx.Response(200, json={"events": events if events is not None else [event()]})
        return httpx.Response(
            201,
            json={
                "id": SESSION,
                "source_id": SOURCE,
                "expires_at": (datetime.now(UTC) + timedelta(minutes=30)).isoformat(),
            },
        )

    def local(request):
        counts["receiver"] += 1
        assert request.url == "http://127.0.0.1:8000/webhooks"
        assert "authorization" not in request.headers
        assert "x-webhook-signature" not in request.headers
        assert request.headers["x-hookstride-local-event-id"] == EVENT
        assert json.loads(request.content)["data"]["secret"] == "payload-secret"
        if receiver_handler:
            return receiver_handler(request)
        return httpx.Response(204)

    def client(**kwargs):
        options.append(kwargs)
        kwargs["transport"] = httpx.MockTransport(remote if "base_url" in kwargs else local)
        return factory(**kwargs)

    monkeypatch.setattr(listen.httpx, "Client", client)
    monkeypatch.setattr(listen.time, "sleep", lambda _: None)
    return (
        dict(
            origin="https://api.example.test", api_version=api_version,
            token=TOKEN,
            project_id=PROJECT,
            source_id=SOURCE,
            target=listen.local_url(8000, "/webhooks"),
            ttl=3600,
            report=reports.append,
        ),
        counts,
        reports,
        options,
    )


@pytest.mark.parametrize("api_version", ["v1", "v2"])
def test_forwarding_acknowledges_and_revokes_on_interrupt(monkeypatch, api_version):
    args, counts, reports, options = listener(monkeypatch, stop_after=1, api_version=api_version)
    listen.run_listener(**args)
    assert counts == {"poll": 2, "ack": 1, "receiver": 1, "revoke": 1}
    assert any("Forwarded" in r for r in reports)
    assert options[1]["trust_env"] is False
    assert options[1]["follow_redirects"] is False
    assert all(TOKEN not in r and "payload-secret" not in r for r in reports)


def test_empty_poll_uses_client_side_delay(monkeypatch):
    args, counts, _, _ = listener(monkeypatch, events=[], stop_after=1)
    sleeps = []
    monkeypatch.setattr(listen.time, "sleep", sleeps.append)
    listen.run_listener(**args)
    assert counts["poll"] == 2
    assert sleeps == [2]


def test_lost_ack_retries_ack_before_next_local_post(monkeypatch):
    args, counts, reports, _ = listener(monkeypatch, ack_failures=1, stop_after=1)
    listen.run_listener(**args)
    assert counts["ack"] == 2
    assert counts["receiver"] == 1
    assert "Connection interrupted · reconnecting" in reports


def test_poll_reconnection_preserves_same_session(monkeypatch):
    args, counts, reports, _ = listener(monkeypatch, poll_failures=1, stop_after=2)
    listen.run_listener(**args)
    assert counts["receiver"] == 1
    assert counts["revoke"] == 1
    assert "Reconnected" in reports


@pytest.mark.parametrize("code", [500, 301, 302, 303, 307, 308])
def test_receiver_failure_or_redirect_never_acknowledged(monkeypatch, code):
    args, counts, reports, _ = listener(
        monkeypatch,
        stop_after=1,
        receiver_handler=lambda _: httpx.Response(
            code,
            headers={"location": "http://169.254.169.254/secrets"},
            text="\x1b[2J" + TOKEN + "payload-secret",
        ),
    )
    listen.run_listener(**args)
    assert counts["receiver"] == 1  # no redirect subrequest
    assert counts["ack"] == 0
    assert any(f"HTTP {code}" in r for r in reports)
    assert all(TOKEN not in r and "\x1b" not in r for r in reports)


def test_receiver_timeout_is_sanitized_and_unacknowledged(monkeypatch):
    def timeout(_request):
        raise httpx.ReadTimeout("private body " + TOKEN)

    args, counts, reports, _ = listener(monkeypatch, stop_after=1, receiver_handler=timeout)
    listen.run_listener(**args)
    assert counts["ack"] == 0
    assert any("Receiver timeout" in r for r in reports)
    assert all(TOKEN not in r for r in reports)


def test_duplicate_delivery_has_stable_local_id(monkeypatch):
    args, counts, _, _ = listener(monkeypatch, stop_after=2)
    listen.run_listener(**args)
    assert counts["receiver"] == counts["ack"] == 2  # receiver deduplicates the stable ID


@pytest.mark.parametrize(
    "data",
    [
        event(source_id=str(uuid.uuid4())),
        event(id="\x1b[2J"),
        event(type="x" * 161),
        event(data=[]),
        event(data={"large": "x" * 65536}),
    ],
)
def test_invalid_or_oversized_events_never_forwarded(monkeypatch, data):
    args, counts, _, _ = listener(monkeypatch, events=[data])
    with pytest.raises(listen.ListenStopped):
        listen.run_listener(**args)
    assert counts["receiver"] == counts["ack"] == 0
    assert counts["revoke"] == 1


def test_malicious_event_type_never_reaches_terminal(monkeypatch):
    args, _, reports, _ = listener(monkeypatch, events=[event(type="\x1b[2J")], stop_after=1)
    listen.run_listener(**args)
    assert all("\x1b" not in r for r in reports)


@pytest.mark.parametrize(
    "path",
    [
        "https://evil.test/",
        "//evil.test",
        "/../admin",
        "/%2e%2e/x",
        "/%2f%2fevil.test",
        "/x?url=http://evil.test",
        "/x#y",
        "/x\ny",
        "/x\\evil",
        "/x/%5c/evil",
    ],
)
def test_unsafe_receiver_paths_rejected(path):
    with pytest.raises(listen.ListenStopped):
        listen.local_url(8000, path)


@pytest.mark.parametrize("code", [401, 403, 404, 410, 302])
def test_auth_revocation_expiry_or_api_redirect_stops(code):
    with (
        httpx.Client(base_url="https://api.example.test", transport=httpx.MockTransport(lambda _: httpx.Response(code))) as client,
        pytest.raises(listen.ListenStopped),
    ):
        listen.api_call(client, f"/control/v2/projects/{PROJECT}/local-sessions/", {}, api_version="v2")


def test_oversized_api_response_is_bounded():
    with (
        httpx.Client(
            base_url="https://api.example.test",
            transport=httpx.MockTransport(
                lambda _: httpx.Response(200, content=b"x" * (listen.MAX_RESPONSE_BYTES + 1))
            )
        ) as client,
        pytest.raises(listen.ListenStopped, match="safety limit"),
    ):
        listen.api_call(client, f"/control/v2/projects/{PROJECT}/local-sessions/", {}, api_version="v2")


def test_listen_requires_project_and_explicit_noninteractive_source(monkeypatch, tmp_path):
    runner = CliRunner()
    monkeypatch.setenv("HOOKSTRIDE_CONFIG_FILE", str(tmp_path / "settings.json"))
    monkeypatch.setenv("HOOKSTRIDE_CONTROL_TOKEN", TOKEN)
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: False)
    with pytest.raises(cli.CLIError, match="Select a project"):
        result = runner.invoke(cli.app, ["listen", "8000"])
        if result.exception:
            raise result.exception
    result = runner.invoke(cli.app, ["--project", PROJECT, "listen", "8000"])
    assert isinstance(result.exception, cli.CLIError)
    assert "--source" in str(result.exception)


def test_listen_console_dispatch_is_allowed_but_history_does_not_store_path(monkeypatch):
    session = cli.Session("dev", None, PROJECT, False, True)
    console = HookstrideConsole(session)
    console.tokens["dev"] = TOKEN
    calls = []
    monkeypatch.setattr(listen, "run_listener", lambda **kw: calls.append(kw))
    assert console.execute_line(f"listen 8000 --path /webhooks --source {SOURCE}")
    assert calls[0]["source_id"] == SOURCE
    assert not _history_safe(f"listen 8000 --path /webhooks --source {SOURCE}")


def test_cli_start_and_bad_options_do_not_connect(monkeypatch):
    runner = CliRunner()
    for args in [["listen", "--help"], ["listen", "0"], ["listen", "65536"]]:
        result = runner.invoke(cli.app, args)
        assert result.exit_code in [0, 2]


def test_resume_uses_existing_session_and_keeps_old_events(monkeypatch):
    factory = httpx.Client
    requests = []
    polls = 0

    def remote(request):
        nonlocal polls
        requests.append(request)
        if request.method == "GET":
            return httpx.Response(
                200,
                json={
                    "sessions": [
                        {
                            "id": SESSION,
                            "source_id": SOURCE,
                            "expires_at": (datetime.now(UTC) + timedelta(minutes=5)).isoformat(),
                        }
                    ]
                },
            )
        if request.url.path.endswith("/poll/"):
            polls += 1
            if polls > 1:
                raise KeyboardInterrupt
            return httpx.Response(200, json={"events": [event()]})
        return httpx.Response(200, json={})

    def client(**kwargs):
        kwargs["transport"] = httpx.MockTransport(
            remote if "base_url" in kwargs else lambda _: httpx.Response(204)
        )
        return factory(**kwargs)

    monkeypatch.setattr(listen.httpx, "Client", client)
    listen.run_listener(
        origin="https://api.example.test", api_version="v2",
        token=TOKEN,
        project_id=PROJECT,
        source_id=SOURCE,
        target=listen.local_url(8000, "/webhooks"),
        ttl=60,
        report=lambda _: None,
        resume=SESSION,
    )
    assert requests[0].method == "GET"
    assert not any(r.method == "POST" and r.url.path.endswith("/local-sessions/") for r in requests)
    assert any(r.url.path.endswith(f"/events/{EVENT}/ack/") for r in requests)


def test_resume_expired_session_does_not_create_replacement(monkeypatch):
    factory = httpx.Client
    requests = []

    def remote(request):
        requests.append(request)
        return httpx.Response(200, json={"sessions": []})

    monkeypatch.setattr(
        listen.httpx,
        "Client",
        lambda **kwargs: factory(**kwargs, transport=httpx.MockTransport(remote)),
    )
    with pytest.raises(listen.ListenStopped, match="no longer active"):
        listen.run_listener(
            origin="https://api.example.test", api_version="v2",
            token=TOKEN,
            project_id=PROJECT,
            source_id=SOURCE,
            target=listen.local_url(8000, "/webhooks"),
            ttl=60,
            report=lambda _: None,
            resume=SESSION,
        )
    assert len(requests) == 1


def test_listener_sanitizes_proxy_setup_failure(monkeypatch):
    def broken_proxy(**_options):
        raise ImportError("Proxy fixture with private details")

    monkeypatch.setattr(httpx, "Client", broken_proxy)
    with pytest.raises(listen.ListenStopped, match="Check the URL and proxy settings") as error:
        listen.run_listener(
            origin="https://api.example.test", api_version="v2", token=TOKEN, project_id=PROJECT, source_id=SOURCE,
            target="http://127.0.0.1:8000/", ttl=60, report=lambda *_args: None,
        )
    assert "private details" not in str(error.value)
    assert TOKEN not in str(error.value)

@pytest.mark.parametrize("path", [
    "/control/v1/projects/11111111-1111-4111-8111-111111111111/local-sessions/",
    "https://evil.example/control/v2/projects/11111111-1111-4111-8111-111111111111/local-sessions/",
    "/control/v2/projects/11111111-1111-4111-8111-111111111111/local-sessions/../",
])
def test_local_forwarding_refuses_non_v2_route_before_network(path):
    def handler(_request):
        pytest.fail("Unexpected network request")

    with (
        httpx.Client(transport=httpx.MockTransport(handler)) as client,
        pytest.raises(listen.ListenStopped, match="Unsupported local forwarding API route"),
    ):
        listen.api_call(client, path, {}, api_version="v2")
