import json
import os
import subprocess
from pathlib import Path

import pytest
from django.core.exceptions import ImproperlyConfigured

from config.testing_workspace_settings import DEV_API_HOST, STAGE_MARKER, workspace_configuration

KEYS = (
    "HOOKSTRIDE_TESTING_WORKSPACE_STAGE",
    "HOOKSTRIDE_TESTING_WORKSPACE_SIMULATION_ENABLED",
)


def test_global_commission_requires_exact_staging_host():
    assert (
        workspace_configuration(
            marker="",
            enabled=False,
            hosts=["hookstride.com"],
        )
        is False
    )
    assert (
        workspace_configuration(
            marker=STAGE_MARKER,
            enabled=True,
            hosts=[DEV_API_HOST, "localhost"],
        )
        is True
    )
    assert (
        workspace_configuration(
            marker=STAGE_MARKER,
            enabled=False,
            hosts=[DEV_API_HOST],
        )
        is True
    )
    for changes in [
        {"marker": ""},
        {"marker": "production"},
        {"hosts": ["api.hookstride.com"]},
        {"hosts": [DEV_API_HOST, "api.hookstride.com"]},
        {"hosts": [DEV_API_HOST, "*"]},
    ]:
        opts = dict(marker=STAGE_MARKER, enabled=True, hosts=[DEV_API_HOST])
        with pytest.raises(ImproperlyConfigured):
            workspace_configuration(**{**opts, **changes})


@pytest.mark.skipif(
    os.environ.get("HOOKSTRIDE_VERIFY_TESTING_COMPOSE") != "1",
    reason="Exact container rendering is checked in the dedicated hosted acceptance step.",
)
def test_source_and_registry_coolify_staging_manifests(tmp_path):
    envfile = tmp_path / "fixture.env"
    dsn = "postgresql://synthetic:synthetic@disposable-db.example.invalid:5432/fixture"
    envfile.write_text(
        f"DATABASE_URL={dsn}\n"
        "DJANGO_SECRET_KEY=synthetic-testing-compose-only-not-a-real-secret-123456789\n"
        f"DJANGO_ALLOWED_HOSTS={DEV_API_HOST}\n"
        "HOOKSTRIDE_FRONTEND_ORIGIN=https://dashboard.example.invalid\n"
        "HOOKSTRIDE_STAGING_DJANGO_IMAGE=fixture.invalid/django:testing\n"
        "HOOKSTRIDE_STAGING_DJANGO_EGRESS_IMAGE=fixture.invalid/egress:testing\n",
    )
    manifests = [
        "docker-compose.coolify.staging.yml",
        "docker-compose.coolify.staging.registry.yml",
    ]
    base = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("HOOKSTRIDE_", "DATABASE_", "DJANGO_"))
    }
    for manifest in manifests:
        for values in [("", "0"), (STAGE_MARKER, "1")]:
            out = subprocess.run(
                [
                    "docker",
                    "compose",
                    "--env-file",
                    str(envfile),
                    "-f",
                    manifest,
                    "config",
                    "--format",
                    "json",
                ],
                check=True,
                env={**base, **dict(zip(KEYS, values, strict=True))},
                capture_output=True,
                text=True,
            )
            services = json.loads(out.stdout)["services"]
            for role in ("api", "worker", "beat"):
                config = services[role]["environment"]
                assert tuple(config[key] for key in KEYS) == values
                assert "HOOKSTRIDE_TESTING_WORKSPACE_ALLOWED_IDS" not in config
                assert config["DATABASE_URL"] == dsn
                assert "HOOKSTRIDE_API_DEV" not in config

    for path in Path(".").glob("docker-compose*.yml"):
        if path.name not in manifests:
            assert not any(key in path.read_text() for key in KEYS)
