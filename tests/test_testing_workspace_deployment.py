import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from config.testing_workspace_settings import (
    DEV_API_HOST,
    DEV_FRONTEND_HOST,
    workspace_configuration,
)

LEGACY_FLAGS = (
    "HOOKSTRIDE_TESTING_WORKSPACE_STAGE",
    "HOOKSTRIDE_TESTING_WORKSPACE_SIMULATION_ENABLED",
)


def test_testing_requires_exact_configured_dev_host_pair():
    hosts = [DEV_API_HOST, DEV_FRONTEND_HOST]
    assert workspace_configuration(hosts=hosts)
    assert workspace_configuration(hosts=["api", *hosts, "localhost", "[::1]", "127.0.0.1"])
    for unsafe in (
        [],
        [DEV_API_HOST],
        [DEV_FRONTEND_HOST],
        ["api.hookstride.com"],
        [DEV_API_HOST, "hookstride-dev.other-tenant.workers.dev"],
        [DEV_API_HOST, "hookstride-other.quarjoba.workers.dev"],
        *(
            [*hosts, host]
            for host in (
                "api.hookstride.com", "hookstride.com", "*", "*.workers.dev",
                ".quarjoba.workers.dev", "hookstride-other.quarjoba.workers.dev",
            )
        ),
    ):
        assert not workspace_configuration(hosts=unsafe), unsafe


def test_actual_dev_cold_start_mounts_testing_and_cleanup_without_flags():
    # Verify the actual URLconf and beat schedule with production-like security
    # defaults and an unconnected DSN, no access to live Coolify or data.
    hosts = [DEV_API_HOST, DEV_FRONTEND_HOST]
    env = {
        key: value for key, value in os.environ.items()
        if not key.startswith(("HOOKSTRIDE_", "DJANGO_", "DATABASE_"))
    }
    env.update({
        "DJANGO_DEBUG": "0",
        "DJANGO_SECRET_KEY": "disposable-workspace-configuration-test-not-a-live-key-123456",
        "DJANGO_SETTINGS_MODULE": "config.settings",
        "DATABASE_URL": "postgresql://fixture:fixture@dev-fixture.example.invalid:5432/fixture",
    })
    code = """
import json
import django
from django.conf import settings
from django.urls import Resolver404, resolve
django.setup()
try:
    route = resolve("/control/v2/testing/workspaces/11111111-1111-4111-8111-111111111111/projects/")
    mounted = bool(route.func)
except Resolver404:
    mounted = False
cleanup = settings.CELERY_BEAT_SCHEDULE.get("prune-testing-simulations", {})
print(json.dumps([
    settings.TESTING_WORKSPACE_STAGING, settings.TESTING_WORKSPACE_SIMULATION_ENABLED,
    settings.ALLOWED_HOSTS, mounted, cleanup.get("task"),
]))
"""
    task = "apps.ingress.tasks.prune_testing_simulations"
    for deployed, old_values, expected in (
        (hosts, (), [True, True, hosts, True, task]),
        (hosts, ("", "0"), [True, True, hosts, True, task]),
        (
            ["api.hookstride.com"], ("coolify-backend-dev", "1"),
            [False, False, ["api.hookstride.com"], False, None],
        ),
        (
            [*hosts, "api.hookstride.com"], ("coolify-backend-dev", "1"),
            [False, False, [*hosts, "api.hookstride.com"], False, None],
        ),
    ):
        result = subprocess.run(
            [sys.executable, "-c", code],
            check=True, capture_output=True, text=True,
            env={
                **env, **(dict(zip(LEGACY_FLAGS, old_values, strict=True)) if old_values else {}),
                "DJANGO_ALLOWED_HOSTS": ",".join(deployed),
            },
        )
        assert json.loads(result.stdout) == expected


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
    stale = dict(zip(LEGACY_FLAGS, ("coolify-backend-dev", "1"), strict=True))
    for manifest in manifests:
        for legacy_settings in ({}, stale):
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
                env={**base, **legacy_settings},
                capture_output=True,
                text=True,
            )
            services = json.loads(out.stdout)["services"]
            for role in ("api", "worker", "beat"):
                config = services[role]["environment"]
                assert all(key not in config for key in LEGACY_FLAGS)
                assert "HOOKSTRIDE_TESTING_WORKSPACE_ALLOWED_IDS" not in config
                assert config["DATABASE_URL"] == dsn
                assert config["DJANGO_ALLOWED_HOSTS"] == f"{DEV_API_HOST},{DEV_FRONTEND_HOST}"
                assert "HOOKSTRIDE_API_DEV" not in config

    for path in Path(".").glob("docker-compose*.yml"):
        if path.name not in manifests:
            assert not any(key in path.read_text() for key in LEGACY_FLAGS)
