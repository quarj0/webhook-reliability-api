import json
import stat
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest

from scripts import staging_traefik_release as route
from scripts.staging_api_release import ReleaseError


def fixture(tmp_path, accept=None):
    return route.Transaction(tmp_path / "cutover.yaml", tmp_path / "pending.json",
                             {"certResolver": "letsencrypt"}, Mock(), accept or Mock())


def test_only_staging_https_and_go_retains_priority():
    config = json.loads(route.route_config("green", {"certResolver": "letsencrypt"}))
    router = config["http"]["routers"][route.ROUTER]
    assert router["rule"] == "Host(`api-dev.hookstride.com`) && PathPrefix(`/`)"
    assert router["entryPoints"] == ["https"]
    assert 100 < router["priority"] < 1000
    assert router["middlewares"] == ["gzip-no-media@docker", route.ROUTER]
    service = config["http"]["services"][route.ROUTER]["loadBalancer"]
    assert service == {"passHostHeader": True, "servers": [
        {"url": "http://hookstride-staging-api-rehearsal-green:8000"}
    ]}
    assert router["tls"] == {"certResolver": "letsencrypt"}


def test_switch_and_detach(tmp_path):
    tx = fixture(tmp_path)
    tx.switch("blue")
    assert route.slot_for(route.read_route(tx.route), tx.tls) == "blue"
    tx.switch("green")
    assert route.slot_for(route.read_route(tx.route), tx.tls) == "green"
    tx.switch(None)
    assert not tx.route.exists() and not tx.journal.exists()


def test_failed_acceptance_rolls_back(tmp_path):
    tx = fixture(tmp_path)
    tx.switch("blue")
    tx.accept = Mock(side_effect=[None, ReleaseError("failed"), None])
    with pytest.raises(ReleaseError, match="previous route restored"):
        tx.switch("green")
    assert route.slot_for(route.read_route(tx.route), tx.tls) == "blue"
    assert not tx.journal.exists()


def test_interrupted_cutover_fences_and_recovers(tmp_path):
    tx = fixture(tmp_path)
    old, new = (route.route_config(slot, tx.tls) for slot in ("blue", "green"))
    route.write_route(tx.journal, json.dumps({"version": 1, "old": old, "new": new}))
    route.write_route(tx.route, new)
    with pytest.raises(ReleaseError, match="Recover interrupted"):
        tx.switch("blue")
    tx.recover()
    assert route.read_route(tx.route) == old and not tx.journal.exists()


def test_failed_recovery_retains_journal(tmp_path):
    tx = fixture(tmp_path)
    candidate = route.route_config("blue", tx.tls)
    route.write_route(tx.journal, json.dumps({"version": 1, "old": None, "new": candidate}))
    route.write_route(tx.route, candidate)
    tx.accept = Mock(side_effect=ReleaseError("failed"))
    with pytest.raises(ReleaseError):
        tx.recover()
    assert tx.journal.exists()
    assert not tx.route.exists()


def test_unknown_route_is_not_overwritten(tmp_path):
    tx = fixture(tmp_path)
    tx.route.write_text("unknown")
    with pytest.raises(ReleaseError, match="Unknown managed route"):
        tx.switch("blue")
    assert tx.route.read_text() == "unknown"


@pytest.mark.parametrize("target", ["blue", None])
def test_emergency_switch_away_from_unhealthy_active_slot(tmp_path, target):
    tx = fixture(tmp_path)
    tx.switch("green")
    tx.accept = Mock(side_effect=lambda slot: (
        pytest.fail("Outgoing route must not be probed") if slot == "green" else None
    ))
    tx.check.reset_mock()
    tx.switch(target, emergency=True)
    tx.check.assert_called_once_with(target)
    tx.accept.assert_called_once_with(target)
    assert route.slot_for(route.read_route(tx.route), tx.tls) == target
    assert not tx.journal.exists()


def test_emergency_rejects_unhealthy_destination(tmp_path):
    tx = fixture(tmp_path)
    tx.switch("green")
    tx.check = Mock(side_effect=ReleaseError("destination unavailable"))
    with pytest.raises(ReleaseError, match="destination unavailable"):
        tx.switch("blue", emergency=True)
    assert route.slot_for(route.read_route(tx.route), tx.tls) == "green"
    assert not tx.journal.exists()


def test_emergency_same_slot_still_requires_public_health(tmp_path):
    tx = fixture(tmp_path)
    tx.switch("green")
    tx.accept = Mock(side_effect=ReleaseError("unhealthy"))
    with pytest.raises(ReleaseError, match="unhealthy"):
        tx.switch("green", emergency=True)
    assert not tx.journal.exists()


def test_explicit_completion_of_interrupted_emergency_switch(tmp_path):
    tx = fixture(tmp_path)
    old, new = (route.route_config(slot, tx.tls) for slot in ("green", "blue"))
    route.write_route(tx.journal, json.dumps({"version": 1, "old": old, "new": new}))
    route.write_route(tx.route, old)
    def check(slot):
        if slot == "green":
            raise ReleaseError("unhealthy previous slot")
    tx.check = Mock(side_effect=check)
    with pytest.raises(ReleaseError, match="unhealthy previous"):
        tx.recover()
    assert tx.journal.exists()
    tx.recover(complete=True)
    assert route.read_route(tx.route) == new and not tx.journal.exists()


def test_emergency_failed_post_switch_gate_retains_recovery_journal(tmp_path):
    tx = fixture(tmp_path)
    tx.switch("green")
    tx.accept = Mock(side_effect=ReleaseError("public verification failed"))
    with pytest.raises(ReleaseError, match="Rollback failed"):
        tx.switch("blue", emergency=True)
    assert tx.journal.exists()
    tx.accept = Mock()
    tx.recover(complete=True)
    tx.accept.assert_called_once_with("blue")
    assert not tx.journal.exists()


def test_complete_requires_pending_transaction(tmp_path):
    tx = fixture(tmp_path)
    with pytest.raises(ReleaseError, match="No pending transaction"):
        tx.recover(complete=True)


@pytest.mark.parametrize("profile, accepted", [
    ({"user": {"email": "synthetic@example.invalid"}}, True),
    ({"email": "synthetic@example.invalid"}, False),
    ({"user": {"email": ""}}, False),
    ({"user": {"email": True}}, False),
    ({"user": []}, False),
])
def test_authenticated_probe_uses_real_profile_shape(monkeypatch, profile, accepted):
    response = Mock(status=200, headers={route.HEADER: "blue"})
    response.read.return_value = json.dumps(profile).encode()
    opener = Mock()
    opener.open.return_value = MagicMock()
    opener.open.return_value.__enter__.return_value = response
    monkeypatch.setattr(route.urllib.request, "build_opener", lambda *args: opener)
    if accepted:
        route.probe("https://api-dev.hookstride.com", "/control/v1/me/", "fixture", "blue")
    else:
        with pytest.raises(ReleaseError, match="did not return a profile"):
            route.probe("https://api-dev.hookstride.com", "/control/v1/me/", "fixture", "blue")


@pytest.mark.parametrize(("path", "uid", "gid", "mode", "accepted"), [
    ("/data/coolify/proxy/dynamic", 9999, 0, stat.S_IFDIR | 0o700, True),
    ("/data/coolify/proxy/dynamic", 0, 0, stat.S_IFDIR | 0o755, True),
    ("/data/coolify/proxy/dynamic", 9999, 0, stat.S_IFDIR | 0o770, False),
    ("/data/coolify/proxy/dynamic", 9999, 9999, stat.S_IFDIR | 0o700, False),
    ("/data/coolify/proxy/dynamic", 1000, 0, stat.S_IFDIR | 0o700, False),
    ("/data/coolify/proxy", 9999, 0, stat.S_IFLNK | 0o700, False),
    ("/data", 9999, 0, stat.S_IFDIR | 0o700, False),
    ("/data", 0, 0, stat.S_IFDIR | 0o775, False),
])
def test_proxy_directory_accepts_only_private_coolify_or_root_layout(
    monkeypatch, path, uid, gid, mode, accepted
):
    def fake_lstat(candidate):
        if str(candidate) == path:
            return SimpleNamespace(st_uid=uid, st_gid=gid, st_mode=mode)
        if candidate.is_relative_to(route.COOLIFY_DATA):
            return SimpleNamespace(st_uid=9999, st_gid=0, st_mode=stat.S_IFDIR | 0o700)
        return SimpleNamespace(st_uid=0, st_gid=0, st_mode=stat.S_IFDIR | 0o755)

    monkeypatch.setattr(Path, "lstat", fake_lstat)
    if accepted:
        route.require_proxy_directory(route.DIRECTORY)
    else:
        with pytest.raises(route.slots.ReleaseError, match="Proxy path must"):
            route.require_proxy_directory(route.DIRECTORY)


@pytest.fixture
def active_preparation(tmp_path, monkeypatch):
    monkeypatch.setattr(route.slots, "STATE", tmp_path)
    monkeypatch.setattr(route, "ROUTE", tmp_path / "route.yaml")
    monkeypatch.setattr(route, "JOURNAL", tmp_path / "pending.json")
    tls = {"certResolver": "letsencrypt"}
    original = route.route_config("blue", tls)
    route.ROUTE.write_text(original)
    f = SimpleNamespace(
        original=original, tls=tls, topology=Mock(return_value=tls),
        docker=Mock(return_value=b""), prepare=Mock(), private=Mock(), public=Mock(),
    )
    monkeypatch.setattr(route, "topology", f.topology)
    monkeypatch.setattr(route.slots, "docker", f.docker)
    monkeypatch.setattr(route.slots, "prepare", f.prepare)
    monkeypatch.setattr(route, "check_candidate", f.private)
    monkeypatch.setattr(route, "wait", f.public)
    return f


def test_prepare_inactive_keeps_verified_active_route(active_preparation, monkeypatch):
    f = active_preparation
    write = Mock(side_effect=AssertionError("prepare must not write the route or journal"))
    monkeypatch.setattr(route, "write_route", write)
    route.prepare_inactive("green", "image", "revision", "token")
    f.private.assert_called_once_with("blue", "token")
    f.public.assert_called_once_with("blue", "token")
    name = route.slots.slot_name("green")
    f.docker.assert_called_once_with("ps", "-a", "--filter", f"name=^/{name}$", "-q")
    f.prepare.assert_called_once_with("green", "image", "revision", baseline=False)
    assert route.ROUTE.read_text() == f.original
    assert not route.JOURNAL.exists()
    write.assert_not_called()


@pytest.mark.parametrize(
    ("scenario", "target", "message"),
    [
        ("active", "blue", "Cannot prepare the active"),
        ("invalid-slot", "unknown", "Invalid slot"),
        ("occupied", "green", "occupied"),
        ("unknown-route", "green", "Unknown managed route"),
        ("no-route", "green", "No verified managed"),
        ("public-journal", "green", "interrupted public"),
        ("private-journal", "green", "interrupted loopback"),
        ("public-unhealthy", "green", "not healthy"),
        ("topology-drift", "green", "changed during verification"),
        ("route-drift", "green", "changed during verification"),
        ("journal-drift", "green", "journal appeared"),
    ],
)
def test_prepare_inactive_rejects_unsafe_state(active_preparation, scenario, target, message):
    f = active_preparation
    if scenario == "occupied":
        f.docker.return_value = b"container-id\n"
    elif scenario == "unknown-route":
        route.ROUTE.write_text("unrecognized file")
    elif scenario == "no-route":
        route.ROUTE.unlink()
    elif scenario == "public-journal":
        route.JOURNAL.write_text("{}")
    elif scenario == "private-journal":
        (route.slots.STATE / "proxy").mkdir()
        (route.slots.STATE / "proxy/cutover.pending.json").write_text("{}")
    elif scenario == "public-unhealthy":
        f.public.side_effect = ReleaseError("Public API not healthy.")
    elif scenario == "topology-drift":
        f.topology.side_effect = [f.tls, {"certResolver": "different"}]
    elif scenario == "route-drift":
        f.public.side_effect = lambda *_: route.ROUTE.write_text(route.route_config("green", f.tls))
    elif scenario == "journal-drift":
        f.public.side_effect = lambda *_: route.JOURNAL.write_text("{}")
    with pytest.raises(ReleaseError, match=message):
        route.prepare_inactive(target, "image", "revision", "token")
    f.prepare.assert_not_called()
