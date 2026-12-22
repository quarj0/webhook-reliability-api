import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from django.core.exceptions import ImproperlyConfigured

from config.testing_workspace_settings import (
    DEV_API_HOST,
    DEV_FRONTEND_HOST,
    STAGE_MARKER,
    workspace_configuration,
)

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
            hosts=[DEV_API_HOST, DEV_FRONTEND_HOST, "localhost"],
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
        {"hosts": [DEV_FRONTEND_HOST]},
        {"hosts": [DEV_API_HOST, "*.workers.dev"]},
        {"hosts": [DEV_API_HOST, ".quarjoba.workers.dev"]},
        {"hosts": [DEV_API_HOST, "hookstride-dev.other-tenant.workers.dev"]},
        {"hosts": [DEV_API_HOST, "hookstride-other.quarjoba.workers.dev"]},
        {"hosts": [DEV_API_HOST, DEV_FRONTEND_HOST, "hookstride.com"]},
    ]:
        opts = dict(marker=STAGE_MARKER, enabled=True, hosts=[DEV_API_HOST])
        with pytest.raises(ImproperlyConfigured):
            workspace_configuration(**{**opts, **changes})


def test_real_dev_hostname_pair_cold_starts_only_under_the_staging_marker():
    # Use the actual configured host pair with production-like security defaults
    # but an unconnected test DSN; never inspect or mutate live Coolify settings.
    hosts = [DEV_API_HOST, DEV_FRONTEND_HOST]
    assert hosts == ["api-dev.hookstride.com", "hookstride-dev.quarjoba.workers.dev"]
    env = {
        key: value for key, value in os.environ.items()
        if not key.startswith(("HOOKSTRIDE_", "DJANGO_", "DATABASE_"))
    }
    env.update({
        "DJANGO_DEBUG": "0",
        "DJANGO_SECRET_KEY": "disposable-workspace-configuration-test-not-a-live-key-123456",
        "DJANGO_ALLOWED_HOSTS": ",".join(hosts),
        "DATABASE_URL": "postgresql://fixture:fixture@dev-fixture.example.invalid:5432/fixture",
    })
    code = (
        "import json; from config import settings; "
        "print(json.dumps([settings.TESTING_WORKSPACE_STAGING, "
        "settings.TESTING_WORKSPACE_SIMULATION_ENABLED, settings.ALLOWED_HOSTS]))"
    )
    for marker, enabled, expected in (
        ("", "0", [False, False, hosts]),
        (STAGE_MARKER, "1", [True, True, hosts]),
    ):
        result = subprocess.run(
            [sys.executable, "-c", code], check=True, capture_output=True, text=True,
            env={**env, **dict(zip(KEYS, (marker, enabled), strict=True))},
        )
        assert json.loads(result.stdout) == expected
    failure = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True,
        env={**env, **dict(zip(KEYS, ("", "1"), strict=True))},
    )
    assert failure.returncode != 0
    assert "Testing workspace configuration requires a staging marker" in failure.stderr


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
        f"DJANGO_ALLOWED_HOSTS={DEV_API_HOST},{DEV_FRONTEND_HOST}\n"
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
                assert config["DJANGO_ALLOWED_HOSTS"] == f"{DEV_API_HOST},{DEV_FRONTEND_HOST}"
                assert "HOOKSTRIDE_API_DEV" not in config

    for path in Path(".").glob("docker-compose*.yml"):
        if path.name not in manifests:
            assert not any(key in path.read_text() for key in KEYS)
