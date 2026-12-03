import json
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
