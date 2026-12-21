from pathlib import Path

import pytest
import yaml


@pytest.mark.parametrize(
    "manifest",
    [
        "docker-compose.api-dev.yml",
        "docker-compose.coolify.staging.yml",
        "docker-compose.coolify.staging.registry.yml",
    ],
)
def test_development_has_no_support_inbox_switch(manifest):
    root = Path(__file__).resolve().parents[1]
    assert "SUPPORT_HUMAN_INBOX_ENABLED" not in (root / manifest).read_text()
    assert "SUPPORT_HUMAN_INBOX_ENABLED" not in (root / "config/settings.py").read_text()


@pytest.mark.parametrize(
    "manifest",
    [
        "docker-compose.api-dev.yml",
        "docker-compose.coolify.staging.yml",
        "docker-compose.coolify.staging.registry.yml",
    ],
)
def test_development_does_not_override_notification_channel_eligibility(manifest):
    source = (Path(__file__).resolve().parents[1] / manifest).read_text()
    assert "HOOKSTRIDE_SLACK_ALERT_PLANS:" not in source
    assert "HOOKSTRIDE_WEBHOOK_ALERT_PLANS:" not in source

@pytest.mark.parametrize(
    "manifest",
    [
        "docker-compose.api-dev.yml",
        "docker-compose.coolify.staging.yml",
        "docker-compose.coolify.staging.registry.yml",
    ],
)
def test_development_django_manifests_pin_saml_origin(manifest):
    root = Path(__file__).resolve().parents[1]
    config = yaml.safe_load((root / manifest).read_text())
    expected = "${HOOKSTRIDE_SAML_SP_ORIGIN:-https://api-dev.hookstride.com}"
    assert config["x-app-env"]["HOOKSTRIDE_SAML_SP_ORIGIN"] == expected
    assert config["services"]["api"]["environment"]["HOOKSTRIDE_SAML_SP_ORIGIN"] == expected


def test_production_manifest_does_not_default_to_dev_saml_origin():
    root = Path(__file__).resolve().parents[1]
    config = yaml.safe_load((root / "docker-compose.coolify.yml").read_text())
    assert "HOOKSTRIDE_SAML_SP_ORIGIN" not in config["x-app-env"]


@pytest.mark.parametrize(
    "manifest",
    [
        "docker-compose.api-dev.yml",
        "docker-compose.coolify.staging.yml",
        "docker-compose.coolify.staging.registry.yml",
    ],
)
def test_development_passkey_recovery_is_explicit_opt_in(manifest):
    root = Path(__file__).resolve().parents[1]
    config = yaml.safe_load((root / manifest).read_text())
    key = "HOOKSTRIDE_BACKUP_PASSKEY_RECOVERY_ENABLED"
    expected = "${HOOKSTRIDE_BACKUP_PASSKEY_RECOVERY_ENABLED:-0}"
    assert config["x-app-env"][key] == expected
    assert config["services"]["api"]["environment"][key] == expected
    assert key not in yaml.safe_load(
        (root / "docker-compose.coolify.yml").read_text()
    )["x-app-env"]
