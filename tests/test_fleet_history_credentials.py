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


def test_preview_uses_the_same_derived_credential_as_history(settings, monkeypatch):
    from types import SimpleNamespace

    import httpx

    from apps.destinations import payload_preview
    from apps.events.go_history import project_history_token

    settings.GO_DASHBOARD_READ_TOKEN = SECRET
    settings.GO_DASHBOARD_ORIGIN = "http://go-dashboard:8088"
    project = SimpleNamespace(id=PROJECT_A, django_admission_epoch=PROJECT_B)

    def renderer(request):
        assert request.headers["Authorization"] == f"Bearer {project_history_token(project)}"
        assert request.headers["Authorization"] != f"Bearer {SECRET}"
        assert request.headers["X-Hookstride-Project"] == str(PROJECT_A)
        return httpx.Response(
            200, json={"available": True}, headers={
                "X-Hookstride-Data-Plane": "go", "X-Hookstride-Private-Destination-Tools-V2": "1",
            },
        )

    with httpx.Client(transport=httpx.MockTransport(renderer)) as client:
        monkeypatch.setattr(payload_preview, "_GO_PREVIEW_CLIENT", client)
        assert payload_preview._go_preview(project, "GET") == {"available": True}
