import pytest

from hookstride_cli import device_auth


@pytest.fixture(autouse=True)
def isolated_auth_storage(monkeypatch, tmp_path):
    monkeypatch.setattr(device_auth, "credential_dir", lambda: tmp_path / "cli-auth")
