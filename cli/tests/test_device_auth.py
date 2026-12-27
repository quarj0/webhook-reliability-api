from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest

from hookstride_cli import device_auth as auth


def session(env="production", **kwargs):
    return SimpleNamespace(environment=env, api_version=kwargs.get("api_version", "v2"),
                           origin=kwargs.get("origin", auth.ORIGINS[env]))


def credential():
    return auth.Credential("whrctl_" + "a"*16 + "_" + "b"*43,
                           datetime.now(UTC) + timedelta(hours=7),
                           "11111111-1111-4111-8111-111111111111")


def test_private_environment_storage_and_legacy_no_leak():
    captured = credential()
    auth._save_credential(session(), captured)
    path = auth.credential_dir() / "production.json"
    assert path.stat().st_mode & 0o777 == 0o600
    assert auth.credential_dir().stat().st_mode & 0o777 == 0o700
    assert auth.load_credential(session()) == captured
    assert auth.load_credential(session("dev")) is None
    assert auth.load_credential(session(api_version="v1")) is None
    assert auth.load_credential(session(origin="https://example.test")) is None
    path.chmod(0o644)
    with pytest.raises(auth.DeviceAuthError):
        auth.load_credential(session())


def test_login_pending_slowdown_then_one_time_store_and_revoke(monkeypatch):
    saved = credential()
    calls, output, opened = [], [], []
    now = [0]
    monkeypatch.setattr(auth.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(auth.time, "sleep", lambda seconds: now.__setitem__(0, now[0]+seconds))
    monkeypatch.setattr(auth.webbrowser, "open", lambda *args, **kw: opened.append(args[0]))
    def respond(request):
        calls.append(request)
        if request.url.path.endswith("start/"):
            return httpx.Response(201, json={"device_code": "c"*43, "user_code": "ABCD-EFGH",
                "verification_uri": auth.VERIFICATION["production"], "expires_in": 600, "interval": 5})
        if request.url.path.endswith("logout/"):
            assert request.headers["authorization"] == "Bearer " + saved.token
            return httpx.Response(204)
        assert "authorization" not in request.headers
        if len(calls) == 2:
            return httpx.Response(400, json={"error": "authorization_pending"})
        if len(calls) == 3:
            return httpx.Response(400, json={"error": "slow_down", "interval": 10})
        return httpx.Response(200, json={"token": saved.token,
            "expires_at": saved.expires_at.isoformat(), "workspace_id": saved.workspace_id})
    monkeypatch.setattr(auth, "_client", lambda s: httpx.Client(
        base_url=s.origin, transport=httpx.MockTransport(respond)))
    assert auth.login(session(), output.append) == saved
    assert now[0] == 20
    assert opened == [auth.VERIFICATION["production"]]
    assert saved.token not in str(output) and "c"*43 not in str(output)
    assert auth.load_credential(session()) == saved
    assert auth.logout(session())
    assert auth.load_credential(session()) is None
    assert len(calls) == 5


def test_uncertain_poll_is_not_retried(monkeypatch):
    calls = []
    def respond(request):
        calls.append(request)
        if len(calls) == 1:
            return httpx.Response(201, json={"device_code": "c"*43, "user_code": "ABCD-EFGH",
                "verification_uri": auth.VERIFICATION["production"], "expires_in": 600, "interval": 5})
        raise httpx.ReadError("synthetic disconnect")
    monkeypatch.setattr(auth.time, "sleep", lambda _: None)
    monkeypatch.setattr(auth, "_client", lambda s: httpx.Client(
        base_url=s.origin, transport=httpx.MockTransport(respond)))
    with pytest.raises(auth.DeviceAuthError, match="stopped"):
        auth.login(session(), lambda _: None, no_browser=True)
    assert len(calls) == 2
    assert auth.load_credential(session()) is None


def test_uncertain_revoke_retains_local_token(monkeypatch):
    saved = credential()
    auth._save_credential(session(), saved)
    monkeypatch.setattr(auth, "_client", lambda s: httpx.Client(
        base_url=s.origin, transport=httpx.MockTransport(lambda _: httpx.Response(503))))
    with pytest.raises(auth.DeviceAuthError):
        auth.logout(session())
    assert auth.load_credential(session()) == saved
