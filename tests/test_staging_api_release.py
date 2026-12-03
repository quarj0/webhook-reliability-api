from copy import deepcopy
from unittest.mock import patch

import pytest

from scripts.staging_api_release import (
    COMMAND,
    HOST,
    PROJECT,
    ReleaseError,
    environment,
    runtime_environment,
    slot_args,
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
        from scripts.staging_api_release import live_source

        assert live_source(require_healthy=False) is source
        with pytest.raises(ReleaseError):
            live_source()
