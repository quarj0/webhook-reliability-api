import json
from unittest.mock import Mock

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
