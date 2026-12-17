"""Verified identity change is account- and session-scoped, not sign-in OTP."""

from datetime import timedelta
from unittest.mock import patch

import pytest
from django.core.cache import cache
from django.test import Client
from django.utils import timezone
from rest_framework.test import APIClient

from apps.controlplane.base import User
from apps.controlplane.models import (
    AccountEmailChange,
    AccountMembership,
    ControlToken,
    EmailChallenge,
    OAuthIdentity,
    UserMFA,
)
from apps.security.mfa_api import issue_api_challenge
from apps.security.passwordless import digest, registered_user
from apps.security.tasks import prune_account_email_changes
from apps.webhooks.models import Account

URL = "/control/v2/security/email-change/"
VERIFY = URL + "verify/"
OLD = "email-change@example.test"
NEW = "new-email@example.test"
CODE = "123456"


def issue(user, name="Dashboard session", mfa_verified=False):
    session, raw = ControlToken.issue(
        user=user, name=name, mfa_verified=mfa_verified,
        expires_at=timezone.now() + timedelta(hours=1),
    )
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION="Bearer " + raw)
    return session, client


@pytest.fixture
def customer(db):
    cache.clear()
    user = User.objects.create_user(username=OLD, email=OLD, first_name="Name")
    account = Account.objects.create(name="Email change", slug="email-change")
    AccountMembership.objects.create(
        user=user, account=account, role=AccountMembership.Role.DEVELOPER,
    )
    token, client = issue(user)
    yield user, token, client
    cache.clear()


@pytest.fixture
def mail():
    with patch("apps.security.email_change_api._mail") as sender, patch(
        "apps.security.email_change_api.secrets.randbelow", return_value=int(CODE)
    ):
        yield sender


def start(client, email=NEW):
    return client.post(URL, {"email": email}, format="json", secure=True)


def confirm(client, challenge, code=CODE):
    return client.post(
        VERIFY, {"challenge": str(challenge), "code": code}, format="json", secure=True,
    )


def test_verified_change_updates_only_own_identity(
    customer, mail, django_capture_on_commit_callbacks,
):
    user, current, client = customer
    other = User.objects.create_user(
        username="unrelated@example.test", email="unrelated@example.test",
    )
    other_session, other_client = issue(other)
    old_session, old_client = issue(user)
    management, _ = issue(user, "Management API access", mfa_verified=True)
    login_challenge = EmailChallenge.objects.create(
        email=OLD, code_digest=digest(f"{OLD}:{CODE}"),
        expires_at=timezone.now() + timedelta(minutes=5),
    )
    consumed_login = EmailChallenge.objects.create(
        email=OLD, code_digest=digest(f"{OLD}:87654321"),
        expires_at=timezone.now() + timedelta(minutes=5), used_at=timezone.now(),
    )
    browser = Client()
    browser.force_login(user)
    pending_mfa = issue_api_challenge(user)
    legacy_stamp = user.get_session_auth_hash()
    response = start(client, "NEW-EMAIL@example.test")
    assert response.status_code == 202, response.content
    assert response.json()["pending_email"] == NEW
    assert set(response.json()) == {"challenge", "pending_email", "expires_at"}
    assert mail.call_count == 1 and mail.call_args.args[0] == NEW and CODE in mail.call_args.args[2]
    challenge = AccountEmailChange.objects.get(user=user)
    assert len(challenge.code_digest) == 64 and challenge.code_digest != CODE
    assert challenge.session_id == current.pk
    assert client.get(URL, secure=True).json()["pending"]["challenge"] == str(challenge.pk)
    assert other_client.get(URL, secure=True).json() == {"pending": None}
    assert old_client.get(URL, secure=True).json() == {"pending": None}
    assert confirm(other_client, challenge.pk).status_code == 400
    assert confirm(old_client, challenge.pk).status_code == 400
    assert other_client.delete(URL, secure=True).status_code == 204
    assert old_client.delete(URL, secure=True).status_code == 204
    challenge.refresh_from_db()
    assert challenge.attempts == 0

    with django_capture_on_commit_callbacks(execute=True):
        changed = confirm(client, challenge.pk)
    assert changed.status_code == 200, changed.content
    assert changed.json()["email"] == NEW
    assert "no-store" in changed["Cache-Control"]
    assert mail.call_count == 2 and mail.call_args.args[0] == OLD
    assert CODE not in mail.call_args.args[2]
    user.refresh_from_db()
    other.refresh_from_db()
    current.refresh_from_db()
    other_session.refresh_from_db()
    management.refresh_from_db()
    old_session.refresh_from_db()
    login_challenge.refresh_from_db()
    consumed_login.refresh_from_db()
    assert user.email == user.username == NEW
    assert user.get_session_auth_hash() != legacy_stamp
    assert not browser.get("/app/", secure=True).wsgi_request.user.is_authenticated
    assert client.post(
        "/control/v2/auth/mfa/enroll/", {"challenge": pending_mfa}, format="json", secure=True,
    ).status_code == 400
    assert other.email == other.username == "unrelated@example.test"
    assert registered_user(NEW) == user
    assert registered_user(OLD) is None
    assert current.is_usable() and other_session.is_usable() and management.is_usable()
    assert not old_session.is_usable()
    assert login_challenge.expires_at <= timezone.now()
    assert consumed_login.expires_at <= timezone.now()
    assert not AccountEmailChange.objects.exists()
    assert confirm(client, challenge.pk).status_code == 400
    # Simulate an old code whose lookup returned a stale user object while
    # the identity change was committing. Final locked lookup must deny it.
    stale = User(pk=user.pk, username=OLD, email=OLD, is_active=True)
    old_code = "12345678"
    stale_challenge = EmailChallenge.objects.create(
        email=OLD, code_digest=digest(f"{OLD}:{old_code}"),
        expires_at=timezone.now() + timedelta(minutes=1),
    )
    with patch("apps.security.passwordless_api.registered_user", return_value=stale):
        denied = APIClient().post("/control/v2/auth/email/verify/", {
            "challenge": str(stale_challenge.pk), "code": old_code,
        }, format="json", secure=True)
    assert denied.status_code == 400


def test_wrong_codes_commit_attempts_and_exhaust_challenge(customer, mail):
    user, _, client = customer
    assert start(client).status_code == 202
    challenge = AccountEmailChange.objects.get(user=user)
    for attempt in range(1, 6):
        assert confirm(client, challenge.pk, "000000").status_code == 400
        challenge.refresh_from_db()
        assert challenge.attempts == attempt
    assert confirm(client, challenge.pk).status_code == 400
    assert client.get(URL, secure=True).json() == {"pending": None}
    user.refresh_from_db()
    assert user.email == OLD
    assert prune_account_email_changes() == 1


def test_expiry_cancel_and_login_challenge_cannot_verify(customer, mail):
    user, _, client = customer
    assert start(client).status_code == 202
    challenge = AccountEmailChange.objects.get(user=user)
    ordinary = EmailChallenge.objects.create(
        email=NEW, code_digest=digest(f"{NEW}:{CODE}"),
        expires_at=timezone.now() + timedelta(minutes=10),
    )
    assert confirm(client, ordinary.pk).status_code == 400
    AccountEmailChange.objects.filter(pk=challenge.pk).update(expires_at=timezone.now())
    assert confirm(client, challenge.pk).status_code == 400
    assert client.delete(URL, secure=True).status_code == 204
    assert not AccountEmailChange.objects.exists()
    assert confirm(client, challenge.pk).status_code == 400


def test_occupied_target_never_receives_code_and_cannot_be_claimed(customer, mail):
    user, _, client = customer
    other = User.objects.create_user(username=NEW, email=NEW)
    assert start(client).status_code == 202
    assert mail.call_count == 0
    challenge = AccountEmailChange.objects.get(user=user)
    assert not challenge.deliverable
    assert confirm(client, challenge.pk).status_code == 400
    user.refresh_from_db()
    other.refresh_from_db()
    assert user.email == OLD and other.email == NEW


def test_target_claimed_after_issue_still_cannot_be_taken(customer, mail):
    user, _, client = customer
    assert start(client).status_code == 202
    challenge = AccountEmailChange.objects.get(user=user)
    other = User.objects.create_user(username=NEW, email=NEW)
    assert confirm(client, challenge.pk).status_code == 400
    user.refresh_from_db()
    other.refresh_from_db()
    assert user.email == OLD and other.email == NEW


def test_requires_dashboard_scope_recent_auth_and_mfa(customer, mail):
    user, current, client = customer
    _, machine = issue(user, "Management API access")
    assert start(machine).status_code == 403
    assert start(APIClient()).status_code == 401
    assert client.post(
        URL, {"email": NEW, "user_id": user.pk}, format="json", secure=True,
    ).status_code == 400
    assert start(client, OLD).status_code == 400
    ControlToken.objects.filter(pk=current.pk).update(
        created_at=timezone.now() - timedelta(minutes=21),
    )
    assert start(client).status_code == 403
    _, fresh = issue(user)
    UserMFA.objects.create(user=user, encrypted_secret="not-used", confirmed_at=timezone.now())
    assert start(fresh).status_code == 403
    verified, fresh_verified = issue(user, mfa_verified=True)
    assert start(fresh_verified).status_code == 202
    challenge = AccountEmailChange.objects.get(user=user)
    ControlToken.objects.filter(pk=verified.pk).update(
        mfa_verified_at=timezone.now() - timedelta(minutes=21),
    )
    assert confirm(fresh_verified, challenge.pk).status_code == 403
    assert mail.call_count == 1


def test_federated_identity_is_not_silently_disconnected(customer, mail):
    user, _, client = customer
    OAuthIdentity.objects.create(user=user, provider="google", subject="test-subject")
    assert start(client).status_code == 403
    assert mail.call_count == 0


def test_resend_rate_limit_and_delivery_failure(customer, mail):
    user, _, client = customer
    mail.side_effect = RuntimeError("provider unavailable")
    assert start(client).status_code == 503
    assert not AccountEmailChange.objects.filter(user=user).exists()
    mail.side_effect = None
    assert start(client).status_code == 429
    assert mail.call_count == 1
