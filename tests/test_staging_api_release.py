from copy import deepcopy
from unittest.mock import patch

import pytest

from scripts.staging_api_release import (
    COMMAND,
    HOST,
    MARKER,
    PROJECT,
    ReleaseError,
    environment,
    live_source,
    runtime_environment,
    slot_args,
    slot_name,
    source_config,
)


def fixture():
    return {
        "Config": {
            "Labels": {"com.docker.compose.project": PROJECT,
                       "com.docker.compose.service": "api"},
            "Cmd": COMMAND,
            "Entrypoint": None,
            "Env": ["DJANGO_DEBUG=0", f"DJANGO_ALLOWED_HOSTS={HOST}",
                    "DATABASE_URL=fixture", "DJANGO_SECRET_KEY=fixture",
                    "PATH=/app/bin", "COOLIFY_TOKEN=fixture"],
        },
        "State": {"Running": True, "Health": {"Status": "healthy"}},
        "HostConfig": {"Privileged": False, "PortBindings": {}},
        "Mounts": [],
        "NetworkSettings": {"Networks": {PROJECT: {}, PROJECT + "_default": {}}},
    }


def test_source_only_staging_api_and_runtime_env():
    source = fixture()
    assert set(source_config(source)) == {PROJECT, PROJECT + "_default"}
    env = runtime_environment(source, {"Config": {"Env": ["PATH=/app/bin"]}})
    assert env["DATABASE_URL"] == "fixture"
    assert "PATH" not in env and "COOLIFY_TOKEN" not in env


@pytest.mark.parametrize("field", ["project", "service", "network", "mount", "privileged", "port"])
def test_reject_unexpected_source(field):
    source = deepcopy(fixture())
    if field in {"project", "service"}:
        source["Config"]["Labels"]["com.docker.compose." + field] = "other"
    elif field == "network":
        source["NetworkSettings"]["Networks"]["production"] = {}
    elif field == "mount":
        source["Mounts"] = [{"Destination": "/data"}]
    elif field == "privileged":
        source["HostConfig"]["Privileged"] = True
    else:
        source["HostConfig"]["PortBindings"] = {"8000/tcp": []}
    with pytest.raises(ReleaseError):
        source_config(source)


@pytest.mark.parametrize("entries", [["SECRET=a\nb"], ["A=1", "A=2"], ["INVALID-KEY=1"]])
def test_invalid_environment(entries):
    with pytest.raises(ReleaseError):
        environment(entries)


def test_slots_are_loopback_only_and_no_workers():
    for slot, port in (("blue", 18081), ("green", 18082)):
        args = slot_args(slot, "sha256:fixture", [PROJECT], "/private/env")
        assert f"127.0.0.1:{port}:8000" in args
        assert "traefik.enable=false" in args
        assert args[-len(COMMAND):] == COMMAND
        assert "--env-file" in args
        assert not any("celery" in arg or "migrate" in arg for arg in args)


@pytest.mark.parametrize("running, health", [(False, "unhealthy"), (True, "unhealthy")])
def test_topology_does_not_require_healthy_source(running, health):
    source = fixture()
    source["State"] = {"Running": running, "Health": {"Status": health}}
    with pytest.raises(ReleaseError):
        source_config(source)
    assert PROJECT in source_config(source, require_healthy=False)
    with (
        patch("scripts.staging_api_release.docker", return_value=b"original"),
        patch("scripts.staging_api_release.inspect", return_value=source),
    ):
        assert live_source(require_healthy=False) is source
        with pytest.raises(ReleaseError):
            live_source()


@pytest.mark.parametrize("require_healthy", [True, False])
def test_live_source_excludes_slots_with_inherited_compose_labels(require_healthy):
    source = fixture()
    blue = fixture()
    green = fixture()
    for color, slot in (("blue", blue), ("green", green)):
        slot["Name"] = "/" + slot_name(color)
        slot["Config"]["Labels"].update({MARKER: color, "traefik.enable": "false"})
    with (
        patch("scripts.staging_api_release.docker", return_value=b"source blue green"),
        patch("scripts.staging_api_release.inspect", side_effect=[source, blue, green]),
    ):
        assert live_source(require_healthy=require_healthy) is source


@pytest.mark.parametrize("name,enabled", [
    ("/another-api", "false"),
    ("/hookstride-staging-api-rehearsal-blue", "true"),
])
def test_live_source_refuses_unrecognized_duplicate_even_with_slot_label(name, enabled):
    candidate = fixture()
    candidate["Name"] = name
    candidate["Config"]["Labels"].update({MARKER: "blue", "traefik.enable": enabled})
    with (
        patch("scripts.staging_api_release.docker", return_value=b"source duplicate"),
        patch("scripts.staging_api_release.inspect", side_effect=[fixture(), candidate]),
        pytest.raises(ReleaseError, match="Expected one Django staging API"),
    ):
        live_source()


@pytest.mark.parametrize("name,running,enabled,host,excluded", [
    ("hookstride-staging-api-rehearsal-blue-before-Aa0Bb1", False, "false", "127.0.0.1", True),
    ("hookstride-staging-api-rehearsal-blue-before-Aa0Bb1", True, "false", "127.0.0.1", False),
    ("hookstride-staging-api-rehearsal-blue-before-Aa0Bb1", False, "true", "127.0.0.1", False),
    ("hookstride-staging-api-rehearsal-blue-before-Aa0Bb1", False, "false", "0.0.0.0", False),
    ("hookstride-staging-api-rehearsal-blue-before-unknown", False, "false", "127.0.0.1", False),
])
def test_topology_only_excludes_explicitly_stopped_private_archived_slot(
    name, running, enabled, host, excluded,
):
    source = fixture()
    archived = fixture()
    archived["Name"] = "/" + name
    archived["State"]["Running"] = running
    archived["Config"]["Labels"].update({MARKER: "blue", "traefik.enable": enabled})
    archived["HostConfig"] = {"PortBindings": {"8000/tcp": [{"HostIp": host, "HostPort": "18081"}]}}
    with (
        patch("scripts.staging_api_release.docker", return_value=b"source archived"),
        patch("scripts.staging_api_release.inspect", side_effect=[source, archived]),
    ):
        if excluded:
            assert live_source(require_healthy=False) is source
        else:
            with pytest.raises(ReleaseError, match="Expected one Django staging API"):
                live_source(require_healthy=False)
