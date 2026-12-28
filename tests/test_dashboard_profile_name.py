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
    response = client.patch(URL, {"full_name": "  Kofi  Mensah Boateng  "}, format="json")
    assert response.status_code == 200, response.content
    profile = dict(response.json())
    assert parse_datetime(profile.pop("date_joined")) == user.date_joined
    assert profile.pop("authentication_method") is None
    assert profile == {
        "id": user.pk, "public_id": str(UserPublicIdentity.for_user(user)),
        "email": "profile@example.test",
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


@pytest.mark.parametrize(
    "method", [ControlToken.LoginMethod.EMAIL_CODE, ControlToken.LoginMethod.GOOGLE],
)
def test_account_metadata_is_bound_to_the_current_session_not_the_user(customer, method):
    user, _, legacy = customer
    _, raw = ControlToken.issue(
        user=user, name="Dashboard session", expires_at=timezone.now() + timedelta(hours=1),
        login_method=method,
    )
    current = APIClient()
    current.credentials(HTTP_AUTHORIZATION="Bearer " + raw)
    response = current.get(URL)
    assert response.status_code == 200
    assert "no-store" in response["Cache-Control"]
    assert parse_datetime(response.json()["user"]["date_joined"]) == user.date_joined
    assert response.json()["user"]["authentication_method"] == method
    assert legacy.get(URL).json()["user"]["authentication_method"] is None
    patched = current.patch(URL, {"full_name": "Safe Name"}, format="json")
    assert patched.json()["authentication_method"] == method
    invalid = current.patch(
        URL, {"full_name": "Safe", "authentication_method": "google"}, format="json",
    )
    assert invalid.status_code == 400
