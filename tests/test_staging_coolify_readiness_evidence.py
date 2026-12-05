import json
from unittest.mock import Mock

import pytest

from scripts import staging_coolify_readiness_evidence as gate
from scripts.staging_api_release import ReleaseError


def app(uuid, value, **settings):
    return {
        "id": value, "uuid": uuid, "git_branch": "backend-dev",
        "docker_compose_location": "/" + gate.APPLICATIONS[uuid],
        "settings": {
            "is_auto_deploy_enabled": False,
            "is_preview_deployments_enabled": False,
            **settings,
        },
    }


def row(application_id="1", status="finished", name="release-a"):
    return {"application_id": application_id, "deployment_uuid": name, "status": status}


@pytest.mark.parametrize("status", ["queued", "in_progress", "unknown", None, []])
def test_rejects_active_or_unrecognized_deployment_states(status):
    read = Mock(return_value={"count": 1, "deployments": [row(status=status)]})
    with pytest.raises(ReleaseError, match="queued or running|Unknown"):
        gate.stable_history(read, "app", "1")


def test_no_truncated_or_ambiguous_history(monkeypatch):
    monkeypatch.setattr(gate, "PAGE_SIZE", 1)
    read = Mock(side_effect=[
        {"count": 2, "deployments": [row()]},
        {"count": 2, "deployments": [row(name="release-b")]},
    ])
    assert gate.stable_history(read, "app", "1") == {
        "release-a": "finished", "release-b": "finished",
    }
    for after in (
        {"count": 3, "deployments": [row(name="release-b")]},
        {"count": 2, "deployments": []},
        {"count": 2, "deployments": [row()]},
        {"count": 2, "deployments": [row(application_id="2", name="release-b")]},
    ):
        read = Mock(side_effect=[{"count": 2, "deployments": [row()]}, after])
        with pytest.raises(ReleaseError):
            gate.stable_history(read, "app", "1")


@pytest.mark.parametrize(
    "setting",
    [
        {"is_auto_deploy_enabled": True},
        {"is_preview_deployments_enabled": True},
        {"is_auto_deploy_enabled": "false"},
        {"is_auto_deploy_enabled": None},
    ],
)
def test_requires_verified_native_settings(setting):
    uuid = next(iter(gate.APPLICATIONS))
    with pytest.raises(ReleaseError, match="enabled or unverified"):
        gate.application_id(app(uuid, 1, **setting), uuid, gate.APPLICATIONS[uuid])


@pytest.fixture
def fixture(tmp_path, monkeypatch):
    tls = {"certResolver": "letsencrypt"}
    route_path = tmp_path / "route.yaml"
    route_path.write_text(gate.route.route_config("blue", tls))
    monkeypatch.setattr(gate.route, "ROUTE", route_path)
    monkeypatch.setattr(gate.route, "JOURNAL", tmp_path / "pending.json")
    monkeypatch.setattr(gate.slots, "STATE", tmp_path)
    monkeypatch.setattr(gate.route, "topology", Mock(return_value=tls))
    monkeypatch.setattr(gate.route, "wait", Mock())
    return route_path


def make_reader():
    sections = {}
    for number, uuid in enumerate(gate.APPLICATIONS, start=1):
        sections[f"/applications/{uuid}"] = app(uuid, number)
        path = f"/deployments/applications/{uuid}?skip=0&take={gate.PAGE_SIZE}"
        sections[path] = {"count": 1, "deployments": [row(str(number))]}
    return sections


def test_snapshot_evidence_does_not_claim_fence_or_authorize_cutover(fixture):
    sections = make_reader()
    original = fixture.read_bytes()
    result = gate.observe(sections.__getitem__, "probe")
    assert result["authenticated_django_and_go_probes_passed"] is True
    assert result["no_visible_active_deployments_at_checks"] is True
    assert result["manual_api_exclusion_proven"] is False
    assert result["ci_fence_verified"] is False
    assert result["cutover_authorized"] is False
    assert fixture.read_bytes() == original


def test_fast_finished_deployment_between_snapshots_rejects_evidence(fixture):
    sections = make_reader()
    uuid = next(iter(gate.APPLICATIONS))
    path = f"/deployments/applications/{uuid}?skip=0&take={gate.PAGE_SIZE}"
    calls = 0

    def read(key):
        nonlocal calls
        if key == path:
            calls += 1
            if calls == 2:
                return {"count": 2, "deployments": [row(), row(name="manual-interleaved")]}
        return sections[key]

    with pytest.raises(ReleaseError, match="activity changed"):
        gate.observe(read, "probe")


def test_pending_or_drifting_routes_reject_before_success(fixture):
    sections = make_reader()
    gate.route.JOURNAL.write_text("{}")
    with pytest.raises(ReleaseError, match="journal exists"):
        gate.observe(sections.__getitem__, "probe")
    gate.route.JOURNAL.unlink()
    gate.route.wait.side_effect = lambda *_a, **_k: fixture.write_text("changed")
    with pytest.raises(ReleaseError, match="route changed"):
        gate.observe(sections.__getitem__, "probe")


def test_coolify_transport_uses_fixed_https_origin_get_and_no_proxy(monkeypatch):
    reply = Mock(status=200)
    reply.read.return_value = json.dumps({"count": 0}).encode()
    opener = Mock()
    opener.open.return_value.__enter__ = Mock(return_value=reply)
    opener.open.return_value.__exit__ = Mock(return_value=False)
    build = Mock(return_value=opener)
    monkeypatch.setattr(gate.urllib.request, "build_opener", build)

    assert gate.read_json("/applications/example", "fixture-only") == {"count": 0}
    request = opener.open.call_args.args[0]
    assert request.get_method() == "GET"
    assert request.full_url == gate.ORIGIN + "/applications/example"
    assert build.call_args.args[0].proxies == {}
    assert isinstance(build.call_args.args[1], gate.route.NoRedirect)
