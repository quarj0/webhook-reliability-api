"""Contract for the current staging artifact as a standalone Docker Image app."""
import json
from pathlib import Path

import pytest

from scripts import staging_api_release as slots

ROOT = Path(__file__).resolve().parents[1]
HOST = "api-dev.hookstride.com"


def test_existing_staging_artifact_is_api_only_non_root_and_internal_port_only():
    dockerfile = (ROOT / "Dockerfile").read_text()
    _, runtime = dockerfile.rsplit(" AS runtime\n", 1)
    instructions = [line for line in runtime.splitlines() if line and not line.startswith("#")]
    assert [line for line in instructions if line.startswith("USER ")] == ["USER appuser"]
    assert [line for line in instructions if line.startswith("EXPOSE ")] == ["EXPOSE 8000"]
    assert not any(line.startswith("ENTRYPOINT ") for line in instructions)
    commands = [json.loads(line.removeprefix("CMD ")) for line in instructions
                if line.startswith("CMD ")]
    assert commands == [slots.COMMAND]
    assert all("--preload" not in cmd and "migrate" not in cmd for cmd in commands)


def test_staging_registry_build_verifies_oci_revision_for_tested_django_image():
    build = (ROOT / "scripts/ci/staging-images.sh").read_text()
    assert "prefix=ghcr.io/quarj0/hookstride-staging" in build
    assert 'docker tag hookstride-api-dev:ci "$(ref django)"' in build
    assert "org.opencontainers.image.revision=$GITHUB_SHA" in build
    assert 'index .Config.Labels "org.opencontainers.image.revision"' in build
    assert "docker image inspect" in build


@pytest.mark.django_db
def test_staging_readiness_requires_proxy_https_and_dependencies(client, monkeypatch, settings):
    # The test database and cache are disposable pytest fixtures, not staging resources.
    settings.ALLOWED_HOSTS = [HOST]
    settings.SECURE_SSL_REDIRECT = True
    settings.SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    settings.CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
    assert client.get("/ready/", HTTP_HOST=HOST).status_code == 301
    headers = {"HTTP_HOST": HOST, "HTTP_X_FORWARDED_PROTO": "https"}
    result = client.get("/ready/", **headers)
    assert result.status_code == 200
    assert result.json()["status"] == "ready"
    assert result.json()["checks"] == {"database": True, "cache": True}
    assert result.json()["database_probe"]["mode"] == "live"

    from django.core.cache import cache
    from django.db import connection

    def offline():
        raise OSError("fixture database unavailable")

    with monkeypatch.context() as patch:
        patch.setattr(connection, "cursor", offline)
        result = client.get("/ready/", **headers)
    assert result.status_code == 503
    assert result.json()["status"] == "not_ready"
    assert result.json()["checks"] == {"database": False, "cache": True}

    with monkeypatch.context() as patch:
        patch.setattr(cache, "get", lambda *_args, **_kwargs: None)
        result = client.get("/ready/", **headers)
    assert result.status_code == 503
    assert result.json()["status"] == "not_ready"
    assert result.json()["checks"] == {"database": True, "cache": False}
