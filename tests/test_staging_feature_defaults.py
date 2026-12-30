from pathlib import Path

import pytest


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
