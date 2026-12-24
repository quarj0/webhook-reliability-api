"""Account isolation, active-only sessions and immediate revocation."""

from datetime import timedelta

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apps.controlplane.base import User
from apps.controlplane.models import ControlToken

URL = "/control/v2/security/sessions/"


def issue(user, *, name="Dashboard session", hours=1):
    return ControlToken.issue(
        user=user, name=name, expires_at=timezone.now() + timedelta(hours=hours),
    )


def client_for(raw):
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION="Bearer " + raw)
    return client


@pytest.fixture
def account(db):
    user = User.objects.create_user(username="sessions@example.test")
    current, raw = issue(user)
    return user, current, client_for(raw)


def test_list_only_own_active_login_sessions(account):
    user, current, client = account
    other_session, _ = issue(user)
    expired, _ = issue(user, hours=-1)
    revoked, _ = issue(user)
    revoked.revoke()
    management, _ = issue(user, name="Management API access")
    other_user = User.objects.create_user(username="other-session@example.test")
    foreign, _ = issue(other_user)
    response = client.get(URL)
    assert response.status_code == 200
    assert "no-store" in response["Cache-Control"]
    data = response.json()
    rows = {row["id"]: row for row in data["sessions"]}
    assert set(rows) == {str(current.pk), str(other_session.pk)}
    assert rows[str(current.pk)]["current"] is True
    assert rows[str(other_session.pk)]["current"] is False
    for row in rows.values():
        assert set(row) == {
            "id", "device", "ip", "metadata_source", "created_at", "last_active",
            "expires_at", "current",
        }
        assert row["device"] is None and row["ip"] is None
    assert not data["has_more"]
    assert data["next_page"] is None
    assert all(str(token.pk) not in rows for token in (expired, revoked, management, foreign))


def test_pagination_and_invalid_query(account):
    user, _, client = account
    issue(user)
    first = client.get(URL, {"page_size": 1}).json()
    second = client.get(URL, {"page_size": 1, "page": first["next_page"]}).json()
    assert first["has_more"] is True
    assert second["has_more"] is False
    assert first["sessions"][0]["id"] != second["sessions"][0]["id"]
    assert client.get(URL, {"page_size": 101}).status_code == 400


def test_revoke_only_another_owned_login_session(account):
    user, current, client = account
    target, raw = issue(user)
    management, _ = issue(user, name="Management API access")
    other = User.objects.create_user(username="foreign@example.test")
    foreign, _ = issue(other)
    assert client.post(f"{URL}{current.pk}/revoke/").status_code == 403
    assert client.post(f"{URL}{foreign.pk}/revoke/").status_code == 404
    assert client.post(f"{URL}{management.pk}/revoke/").status_code == 404
    assert client_for(raw).get(URL).status_code == 200
    response = client.post(f"{URL}{target.pk}/revoke/")
    assert response.status_code == 204
    assert "no-store" in response["Cache-Control"]
    assert client_for(raw).get(URL).status_code == 401
    assert client.post(f"{URL}{target.pk}/revoke/").status_code == 404
    for token in (current, management, foreign):
        token.refresh_from_db()
        assert token.is_usable()


def test_management_and_anonymous_cannot_manage_sessions(account):
    user, current, _ = account
    _, raw = issue(user, name="Management API access")
    machine = client_for(raw)
    assert machine.get(URL).status_code == 403
    assert machine.post(f"{URL}{current.pk}/revoke/").status_code == 403
    assert APIClient().get(URL).status_code == 401
