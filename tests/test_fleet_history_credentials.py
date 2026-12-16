from uuid import UUID

import pytest

from apps.controlplane.go_history_key import fleet_history_token, history_key_digest

PROJECT_A = UUID("11111111-1111-1111-1111-111111111111")
PROJECT_B = UUID("22222222-2222-2222-2222-222222222222")
SECRET = "whdr_" + "ab" * 32


def test_fleet_history_credentials_are_deterministic_and_project_scoped():
    token = fleet_history_token(SECRET, PROJECT_A)
    assert token == fleet_history_token(SECRET, PROJECT_A)
    assert token != SECRET
    assert token != fleet_history_token(SECRET, PROJECT_B)
    assert history_key_digest(token, PROJECT_A) != history_key_digest(token, PROJECT_B)
    assert token != fleet_history_token("whdr_" + "cd" * 32, PROJECT_A)


@pytest.mark.parametrize("secret", ["", "invalid", "whdr_" + "z" * 64])
def test_fleet_history_rejects_invalid_secret(secret):
    with pytest.raises(ValueError):
        fleet_history_token(secret, PROJECT_A)
