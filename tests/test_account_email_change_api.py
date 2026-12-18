from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.utils import timezone
from rest_framework.test import APIClient

from apps.controlplane.account_erasure import digest
from apps.controlplane.base import _issue_control_token
from apps.controlplane.models import AccountEmailChange, ControlToken

User = get_user_model()
pytestmark = pytest.mark.django_db


def _authed_client(user, *, created_offset=timedelta()):
    token, raw = _issue_control_token(user, name="Dashboard session")
    if created_offset:
        ControlToken.objects.filter(pk=token.pk).update(
            created_at=timezone.now() - created_offset
        )
        token.refresh_from_db()
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {raw}")
    return client, token


def test_email_change_happy_path_and_revokes_other_sessions(
    monkeypatch, django_capture_on_commit_callbacks
):
    sent = []
    monkeypatch.setattr(
        "apps.security.email_change_api._mail",
        lambda to, subj, body: sent.append((to, subj, body)),
    )
    user = User.objects.create_user(username="old@example.com", email="old@example.com")
    client, current = _authed_client(user)
    _, other = _authed_client(user)

    with django_capture_on_commit_callbacks(execute=True):
        res = client.post(
            "/control/v2/account/email-change/",
            {"email": "new@example.com"},
            format="json",
        )
    assert res.status_code == 202
    assert res.data["pending_email"] == "new@example.com"
    assert len(sent) == 1

    code = next(
        word for word in sent[0][2].split() if word.isdigit() and len(word) == 6
    )
    with django_capture_on_commit_callbacks(execute=True):
        confirm = client.post(
            "/control/v2/account/email-change/confirm/", {"code": code}, format="json"
        )
    assert confirm.status_code == 200
    assert confirm.data["email"] == "new@example.com"

    user.refresh_from_db()
    assert user.email == "new@example.com"
    assert user.username == "new@example.com"
    assert not AccountEmailChange.objects.filter(user=user).exists()

    current.refresh_from_db()
    other.refresh_from_db()
    assert current.is_active is True
    assert other.is_active is False
    assert sent[-1][0] == "old@example.com"


def test_rejects_duplicate_and_same_email():
    user = User.objects.create_user(username="a@example.com", email="a@example.com")
    User.objects.create_user(username="b@example.com", email="b@example.com")
    client, _ = _authed_client(user)

    assert (
        client.post(
            "/control/v2/account/email-change/",
            {"email": "a@example.com"},
            format="json",
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/control/v2/account/email-change/",
            {"email": "b@example.com"},
            format="json",
        ).status_code
        == 400
    )


def test_rejects_stale_session():
    user = User.objects.create_user(
        username="stale@example.com", email="stale@example.com"
    )
    client, _ = _authed_client(user, created_offset=timedelta(minutes=25))

    res = client.post(
        "/control/v2/account/email-change/",
        {"email": "fresh@example.com"},
        format="json",
    )
    assert res.status_code == 403


def test_wrong_code_locks_out_after_five_attempts():
    user = User.objects.create_user(
        username="lock@example.com", email="lock@example.com"
    )
    client, session = _authed_client(user)
    AccountEmailChange.objects.create(
        user=user,
        session=session,
        new_email="next@example.com",
        code_digest=digest("123456"),
        expires_at=timezone.now() + timedelta(minutes=10),
    )

    for _ in range(5):
        res = client.post(
            "/control/v2/account/email-change/confirm/",
            {"code": "000000"},
            format="json",
        )
        assert res.status_code == 400
    assert not AccountEmailChange.objects.filter(user=user).exists()


def test_email_change_rejects_overlong_username(monkeypatch):
    cache.clear()
    monkeypatch.setattr("apps.security.email_change_api._mail", lambda *a: None)
    user = User.objects.create_user(username="short@example.com", email="short@example.com")
    client, _ = _authed_client(user)

    too_long = ("a" * 145) + "@example.com"
    res = client.post("/control/v2/account/email-change/", {"email": too_long}, format="json")
    assert res.status_code == 400


def test_email_change_preserves_management_token_and_logs_out_django_session(
    monkeypatch, django_capture_on_commit_callbacks
):
    cache.clear()

    def fail_mail(*_args, **_kwargs):
        from rest_framework.exceptions import ValidationError

        raise ValidationError("SMTP unavailable")

    sent = []
    monkeypatch.setattr(
        "apps.security.email_change_api._mail",
        lambda to, subj, body: sent.append((to, subj, body)),
    )
    user = User.objects.create_user(username="owner@example.com", email="owner@example.com")
    client, _ = _authed_client(user)
    _, other_dashboard = _authed_client(user)
    mgmt_token, _ = _issue_control_token(user, name="CI management token")

    old_hash = user.get_session_auth_hash()

    with django_capture_on_commit_callbacks(execute=True):
        start = client.post(
            "/control/v2/account/email-change/",
            {"email": "updated@example.com"},
            format="json",
        )
    assert start.status_code == 202
    code = next(word for word in sent[0][2].split() if word.isdigit() and len(word) == 6)
    monkeypatch.setattr("apps.security.email_change_api._mail", fail_mail)

    with django_capture_on_commit_callbacks(execute=True):
        confirm = client.post(
            "/control/v2/account/email-change/confirm/", {"code": code}, format="json"
        )
    assert confirm.status_code == 200

    other_dashboard.refresh_from_db()
    mgmt_token.refresh_from_db()
    assert other_dashboard.is_active is False
    assert mgmt_token.is_active is True
    user.refresh_from_db()
    assert user.get_session_auth_hash() != old_hash
