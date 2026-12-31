"""Account-level dashboard display-name contract, independent of projects."""

from datetime import timedelta

import pytest
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework.test import APIClient

from apps.controlplane.base import User
from apps.controlplane.models import ControlToken, UserPublicIdentity

URL = "/control/v2/me/"


@pytest.fixture
def customer(db):
    user = User.objects.create_user(
        username="profile@example.test", email="profile@example.test",
        first_name="Original", last_name="Name",
    )
    session, raw = ControlToken.issue(
        user=user, name="Dashboard session", expires_at=timezone.now() + timedelta(hours=1),
    )
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION="Bearer " + raw)
    return user, session, client


def test_name_edit_is_account_scoped_and_persisted(customer):
    user, session, client = customer
    other = User.objects.create_user(
        username="other@example.test", email="other@example.test",
        first_name="Other", last_name="Account",
    )
    identity = str(UserPublicIdentity.for_user(user))
    assert identity != str(UserPublicIdentity.for_user(other))
    response = client.patch(URL, {"full_name": "  Kofi  Mensah Boateng  "}, format="json")
    assert response.status_code == 200, response.content
    assert parse_datetime(response.json()["date_joined"]) == user.date_joined
    assert response.json() == {
        "date_joined": response.json()["date_joined"], "authentication_method": None,
        "id": user.pk, "email": "profile@example.test", "public_id": identity,
        "first_name": "Kofi", "last_name": "Mensah Boateng",
    }
    assert "no-store" in response["Cache-Control"]
    user.refresh_from_db()
    other.refresh_from_db()
    session.refresh_from_db()
    assert user.get_full_name() == "Kofi Mensah Boateng"
    assert user.username == user.email == "profile@example.test"
    assert other.get_full_name() == "Other Account"
    assert session.is_usable()
    assert client.get(URL).json()["user"] == response.json()


@pytest.mark.parametrize("payload", [
    {},
    {"full_name": ""},
    {"full_name": "  "},
    {"full_name": 42},
    {"full_name": "A\nB"},
    {"full_name": "A" * 151},
    {"full_name": "A " + "B" * 151},
    {"full_name": "Valid", "email": "other@example.test"},
    {"full_name": "Valid", "is_staff": True},
    {"full_name": "Valid", "user_id": 17},
    {"full_name": "Valid", "public_id": "00000000-0000-0000-0000-000000000001"},
])
def test_rejects_invalid_names_and_other_identity_fields(customer, payload):
    user, _, client = customer
    assert client.patch(URL, payload, format="json").status_code == 400
    user.refresh_from_db()
    assert user.get_full_name() == "Original Name"
    assert not user.is_staff


def test_single_name_is_supported(customer):
    user, _, client = customer
    assert client.patch(URL, {"full_name": "Akwasi"}, format="json").status_code == 200
    user.refresh_from_db()
    assert user.first_name == "Akwasi"
    assert user.last_name == ""


def test_machine_credentials_and_expired_sessions_cannot_edit(customer):
    user, session, client = customer
    assert APIClient().patch(URL, {"full_name": "Denied"}, format="json").status_code == 401
    _, raw = ControlToken.issue(
        user=user, name="Management API access",
        expires_at=timezone.now() + timedelta(hours=1), mfa_verified=True,
    )
    machine = APIClient()
    machine.credentials(HTTP_AUTHORIZATION="Bearer " + raw)
    assert machine.patch(URL, {"full_name": "Denied"}, format="json").status_code == 403
    session.revoke()
    assert client.patch(URL, {"full_name": "Denied"}, format="json").status_code == 401
    user.refresh_from_db()
    assert user.get_full_name() == "Original Name"


@pytest.mark.parametrize("method", ["email_code", "google", "password"])
def test_current_session_method_on_read_and_edit(customer, method):
    user, _, client = customer
    _, raw = ControlToken.issue(
        user=user, name="Dashboard session", login_method=method,
        expires_at=timezone.now() + timedelta(hours=1),
    )
    client.credentials(HTTP_AUTHORIZATION="Bearer " + raw)
    assert client.get(URL).json()["user"]["authentication_method"] == method
    updated = client.patch(URL, {"full_name": "Updated"}, format="json")
    assert updated.json()["authentication_method"] == method
    assert client.patch(URL, {"full_name": "X", "authentication_method": "google"},
                        format="json").status_code == 400
