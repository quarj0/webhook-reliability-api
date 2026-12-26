"""Synthetic native observer context and exact metadata only."""

import json

import private_controller_observation as native
import pytest

CONTROL = "1" * 40
SOURCE = "2" * 40
TOOLS = "3" * 40


def context(monkeypatch):
    values = {
        "RUNNER_ENVIRONMENT": "github-hosted",
        "GITHUB_REPOSITORY": native.CONTROL,
        "GITHUB_REF": "refs/heads/main",
        "GITHUB_SHA": CONTROL,
        "GITHUB_WORKFLOW_SHA": CONTROL,
        "GITHUB_WORKFLOW_REF": f"{native.CONTROL}/{native.WORKFLOW}@refs/heads/main",
        "GITHUB_EVENT_NAME": "workflow_dispatch",
        "GITHUB_ACTOR": "quarj0",
        "GITHUB_TRIGGERING_ACTOR": "quarj0",
        "GITHUB_JOB": "private-bridge-observer",
        "GITHUB_RUN_ID": "123456789",
        "GITHUB_RUN_ATTEMPT": "1",
    }
    for k, v in values.items():
        monkeypatch.setenv(k, v)

    def gh(path, paginate=False):
        if path.endswith("/git/ref/heads/main"):
            return json.dumps({"object": {"sha": CONTROL}}).encode()
        if path.startswith("repos/"):
            return json.dumps(
                {"full_name": native.CONTROL, "private": True, "fork": False}
            ).encode()
        if path == native.ENDPOINT:
            return json.dumps(
                {
                    "name": "hookstride-production-django-legacy-bridge",
                    "visibility": "private",
                    "repository": {"full_name": native.CONTROL, "private": True},
                    "version_count": 2,
                }
            ).encode()
        assert paginate
        return json.dumps(
            [
                {
                    "id": native.PARTIAL_ID,
                    "name": native.PARTIAL_DIGEST,
                    "metadata": {"container": {"tags": []}},
                },
                {
                    "id": 1234,
                    "name": native.MARKER_DIGEST,
                    "metadata": {"container": {"tags": [native.MARKER]}},
                },
            ]
        ).encode()

    monkeypatch.setattr(native, "gh", gh)
    monkeypatch.setattr(
        native.subprocess,
        "check_output",
        lambda *_a, **_kw: f"{SOURCE}\trefs/heads/main\n".encode(),
    )
    monkeypatch.setattr(native, "deny_anonymous", lambda ref: ref == native.MARKER)


@pytest.mark.parametrize("wrong", ["none", "repo", "event", "ref", "actor", "source", "job"])
def test_native_read_only_metadata(monkeypatch, wrong):
    context(monkeypatch)
    if wrong == "repo":
        monkeypatch.setenv("GITHUB_REPOSITORY", native.SOURCE)
    elif wrong == "event":
        monkeypatch.setenv("GITHUB_EVENT_NAME", "push")
    elif wrong == "ref":
        monkeypatch.setenv("GITHUB_REF", "refs/heads/dev")
    elif wrong == "actor":
        monkeypatch.setenv("GITHUB_TRIGGERING_ACTOR", "other")
    elif wrong == "job":
        monkeypatch.setenv("GITHUB_JOB", "unreviewed")
    source = "4" * 40 if wrong == "source" else SOURCE
    if wrong != "none":
        with pytest.raises(ValueError):
            native.observe("metadata", CONTROL, source, TOOLS, "", "", None, None)
    else:
        doc = native.observe("metadata", CONTROL, source, TOOLS, "", "", None, None)
        assert doc["bridge_proof"] is None and doc["anonymous_denied"] is True
        assert doc["acl_reviewed"] is False and doc["deployment_authorized"] is False
        assert doc["run_id"] == 123456789


def test_docker_never_inherits_workflow_token(monkeypatch):
    from registry_roundtrip_observation import docker_environment

    monkeypatch.setenv("GH_TOKEN", "synthetic-do-not-forward")
    monkeypatch.setenv("BASE_CONFIG_B64", "synthetic-do-not-forward")
    monkeypatch.setenv("DOCKER_CONFIG", "/tmp/isolated-fixture")
    env = docker_environment()
    assert env["DOCKER_CONFIG"] == "/tmp/isolated-fixture"
    assert "GH_TOKEN" not in env and "BASE_CONFIG_B64" not in env


def test_inert_private_workflow_template():
    from pathlib import Path

    import yaml

    path = Path(__file__).parent / "templates/private-bridge-observer.yml"
    raw = path.read_text()
    doc = yaml.safe_load(raw)
    expected = {"contents": "read", "packages": "read"}
    assert doc["permissions"] == expected
    job = doc["jobs"]["private-bridge-observer"]
    assert job["permissions"] == expected and job["runs-on"] == "ubuntu-24.04"
    assert job["timeout-minutes"] == 10
    assert "workflow_dispatch" in raw
    assert "TOOLS_SHA: 8eaf6491ca92c803454da68494d2bd6a7f56eba6" in raw
    assert (
        "docker push" not in raw and "id-token: write" not in raw and "packages: write" not in raw
    )
    assert "path: ${{ env.EVIDENCE_DIR }}/evidence.json" in raw
    assert "HOOKSTRIDE_HISTORICAL_BASE_MANIFEST_B64" in raw
    assert "HOOKSTRIDE_HISTORICAL_BASE_CONFIG_B64" in raw
