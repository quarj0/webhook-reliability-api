from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def load(path):
    return yaml.safe_load((ROOT / path).read_text())


def test_optional_overlay_only_attaches_existing_redis_to_an_external_network():
    base = load("docker-compose.coolify.staging.registry.yml")
    overlay = load("deploy/staging-pilot/redis-network.compose.yml")
    redis = base["services"]["redis"]
    assert "ports" not in redis
    assert "networks" not in redis  # Implicit default that the overlay must preserve.
    assert redis["volumes"] == ["redis_data:/data"]
    assert overlay == {
        "services": {
            "redis": {
                "networks": {
                    "default": {},
                    "staging_api_pilot": {"aliases": ["hookstride-staging-django-redis"]},
                },
            },
        },
        "networks": {
            "staging_api_pilot": {"external": True, "name": "hookstride-staging-api-pilot"},
        },
    }


def test_normal_release_does_not_enable_pilot_network():
    for relative in (
        ".github/workflows/staging-compose-release.yml",
        "scripts/ci/deploy-coolify-staging.sh",
        "docker-compose.coolify.staging.registry.yml",
        "docker-compose.coolify.yml",
    ):
        content = (ROOT / relative).read_text()
        assert "redis-network.compose.yml" not in content
        assert "hookstride-staging-api-pilot" not in content
