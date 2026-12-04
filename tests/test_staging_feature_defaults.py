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
def test_development_support_inbox_is_default_on(manifest):
    source = (Path(__file__).resolve().parents[1] / manifest).read_text()
    # Empty or absent settings must not opt these stacks out.
    assert source.count('SUPPORT_HUMAN_INBOX_ENABLED: "${SUPPORT_HUMAN_INBOX_ENABLED:-1}"') == 1
