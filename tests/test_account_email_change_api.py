from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.utils import timezone
from rest_framework.test import APIClient

from apps.controlplane.account_erasure import digest
from apps.controlplane.base import _issue_control_token
from apps.controlplane.models import (
    AccountEmailChange,
    AccountMembership,
    ControlToken,
    EmailChallenge,
    OAuthIdentity,
)
from apps.security.email_change_api import _generation
from apps.security.mfa_api import issue_api_challenge
from apps.security.passwordless import digest as login_digest
from apps.security.tasks import prune_account_email_changes
from apps.webhooks.models import Account

User = get_user_model()
pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def clear_throttles():
    cache.clear()
    yield
    cache.clear()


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
            format="json", secure=True,
        )
    assert res.status_code == 202
    assert res.data["pending_email"] == "new@example.com"
    assert len(sent) == 1

    code = next(
        word for word in sent[0][2].split() if word.isdigit() and len(word) == 6
    )
    with django_capture_on_commit_callbacks(execute=True):
        confirm = client.post(
            "/control/v2/account/email-change/confirm/",
            {"code": code, "challenge": res.data["challenge"]}, format="json", secure=True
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
            format="json", secure=True,
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/control/v2/account/email-change/",
            {"email": "b@example.com"},
            format="json", secure=True,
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
        format="json", secure=True,
    )
    assert res.status_code == 403


def test_wrong_code_locks_out_after_five_attempts(monkeypatch, django_capture_on_commit_callbacks):
    user = User.objects.create_user(
        username="lock@example.com", email="lock@example.com"
    )
    client, _ = _authed_client(user)
    monkeypatch.setattr("apps.security.email_change_api._mail", lambda *args: None)
    monkeypatch.setattr("apps.security.email_change_api.secrets.randbelow", lambda _: 123456)
    with django_capture_on_commit_callbacks(execute=True):
        result = client.post(
            "/control/v2/account/email-change/", {"email": "next@example.com"},
            format="json", secure=True,
        )
    assert result.status_code == 202
    pending = AccountEmailChange.objects.get(user=user)

    for _ in range(5):
        res = client.post(
            "/control/v2/account/email-change/confirm/",
            {"code": "000000", "challenge": _generation(pending)},
            format="json", secure=True,
        )
        assert res.status_code == 400
    assert not AccountEmailChange.objects.filter(user=user).exists()


def test_email_change_rejects_overlong_username(monkeypatch):
    cache.clear()
    monkeypatch.setattr("apps.security.email_change_api._mail", lambda *a: None)
    user = User.objects.create_user(username="short@example.com", email="short@example.com")
    client, _ = _authed_client(user)

    too_long = ("a" * 145) + "@example.com"
    res = client.post(
        "/control/v2/account/email-change/", {"email": too_long}, format="json", secure=True,
    )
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
            format="json", secure=True,
        )
    assert start.status_code == 202
    code = next(word for word in sent[0][2].split() if word.isdigit() and len(word) == 6)
    monkeypatch.setattr("apps.security.email_change_api._mail", fail_mail)

    with django_capture_on_commit_callbacks(execute=True):
        confirm = client.post(
            "/control/v2/account/email-change/confirm/",
            {"code": code, "challenge": start.data["challenge"]}, format="json", secure=True
        )
    assert confirm.status_code == 200

    other_dashboard.refresh_from_db()
    mgmt_token.refresh_from_db()
    assert other_dashboard.is_active is False
    assert mgmt_token.is_active is True
    user.refresh_from_db()
    assert user.get_session_auth_hash() != old_hash


def test_pending_change_is_visible_and_cancellable_only_in_issuing_session(
    monkeypatch, django_capture_on_commit_callbacks
):
    monkeypatch.setattr("apps.security.email_change_api._mail", lambda *a: None)
    user = User.objects.create_user(username="owner@example.test", email="owner@example.test")
    other = User.objects.create_user(username="other@example.test", email="other@example.test")
    client, session = _authed_client(user)
    same_account, _ = _authed_client(user)
    unrelated, _ = _authed_client(other)
    url = "/control/v2/account/email-change/"
    with django_capture_on_commit_callbacks(execute=True):
        started = client.post(url, {"email": "new@example.test"}, format="json", secure=True)
    assert started.status_code == 202
    pending = AccountEmailChange.objects.get(user=user)
    assert pending.session_id == session.pk
    assert client.get(url, secure=True).data["pending"]["challenge"] == _generation(pending)
    assert "no-store" in started["Cache-Control"]
    for denied in (same_account, unrelated):
        assert denied.get(url, secure=True).data == {"pending": None}
        assert denied.delete(
            url, {"challenge": _generation(pending)}, format="json", secure=True,
        ).status_code == 204
        assert denied.post(
            url + "confirm/", {"code": "123456", "challenge": _generation(pending)},
            format="json", secure=True,
        ).status_code == 400
    pending.refresh_from_db()
    assert pending.attempts == 0
    assert client.delete(
        url, {"challenge": _generation(pending)}, format="json", secure=True,
    ).status_code == 204
    assert not AccountEmailChange.objects.filter(user=user).exists()


def test_linked_identity_and_reserved_username_cannot_change(monkeypatch):
    monkeypatch.setattr("apps.security.email_change_api._mail", lambda *a: None)
    user = User.objects.create_user(username="owner@example.test", email="owner@example.test")
    client, _ = _authed_client(user)
    User.objects.create_user(username="reserved@example.test", email="different@example.test")
    url = "/control/v2/account/email-change/"
    assert client.post(
        url, {"email": "reserved@example.test"}, format="json", secure=True,
    ).status_code == 400
    OAuthIdentity.objects.create(user=user, provider="google", subject="linked")
    assert client.post(
        url, {"email": "new@example.test"}, format="json", secure=True,
    ).status_code == 403
    assert not AccountEmailChange.objects.filter(user=user).exists()


def test_previous_identity_proofs_cannot_create_new_sessions(
    monkeypatch, django_capture_on_commit_callbacks
):
    sent = []
    monkeypatch.setattr(
        "apps.security.email_change_api._mail", lambda to, subject, body: sent.append(body)
    )
    old_email, new_email = "owner@example.test", "new@example.test"
    user = User.objects.create_user(username=old_email, email=old_email)
    account = Account.objects.create(name="Email proof test", slug="email-proof-test")
    AccountMembership.objects.create(
        user=user, account=account, role=AccountMembership.Role.DEVELOPER,
    )
    client, _ = _authed_client(user)
    old_login = EmailChallenge.objects.create(
        email=old_email, code_digest=login_digest(f"{old_email}:12345678"),
        expires_at=timezone.now() + timedelta(minutes=5),
    )
    consumed_login = EmailChallenge.objects.create(
        email=old_email, code_digest=login_digest(f"{old_email}:87654321"),
        expires_at=timezone.now() + timedelta(minutes=5), used_at=timezone.now(),
    )
    pending_mfa = issue_api_challenge(user)
    url = "/control/v2/account/email-change/"
    with django_capture_on_commit_callbacks(execute=True):
        start = client.post(url, {"email": new_email}, format="json", secure=True)
    assert start.status_code == 202
    code = next(word for word in sent[0].split() if word.isdigit() and len(word) == 6)
    with django_capture_on_commit_callbacks(execute=True):
        changed = client.post(
            url + "confirm/", {"code": code, "challenge": start.data["challenge"]},
            format="json", secure=True,
        )
    assert changed.status_code == 200
    for login in (old_login, consumed_login):
        login.refresh_from_db()
        assert login.expires_at <= timezone.now()
    anonymous = APIClient()
    assert anonymous.post(
        "/control/v2/auth/mfa/enroll/", {"challenge": pending_mfa}, format="json", secure=True,
    ).status_code == 400
    # Simulate a concurrent email verification seeing a stale user before it
    # acquires the same identity lock used by the address mutation.
    stale_proof = EmailChallenge.objects.create(
        email=old_email, code_digest=login_digest(f"{old_email}:12345678"),
        expires_at=timezone.now() + timedelta(minutes=5),
    )
    monkeypatch.setattr("apps.security.passwordless_api.registered_user", lambda _: user)
    assert anonymous.post(
        "/control/v2/auth/email/verify/", {"challenge": str(stale_proof.pk), "code": "12345678"},
        format="json", secure=True,
    ).status_code == 400


def test_prune_orphaned_or_expired_email_change():
    user = User.objects.create_user(username="owner@example.test", email="owner@example.test")
    _, session = _authed_client(user)
    AccountEmailChange.objects.create(
        user=user, session=session, new_email="next@example.test",
        code_digest=digest("123456"), expires_at=timezone.now() + timedelta(minutes=10),
    )
    session.delete()
    assert prune_account_email_changes() == 1
    assert not AccountEmailChange.objects.filter(user=user).exists()


def test_stale_generation_cannot_confirm_or_cancel_replacement(
    monkeypatch, django_capture_on_commit_callbacks,
):
    monkeypatch.setattr("apps.security.email_change_api._mail", lambda *args: None)
    monkeypatch.setattr("apps.security.email_change_api.secrets.randbelow", lambda _: 123456)
    user = User.objects.create_user(username="old@example.test", email="old@example.test")
    client, _ = _authed_client(user)
    url = "/control/v2/account/email-change/"
    with django_capture_on_commit_callbacks(execute=True):
        first = client.post(url, {"email": "first@example.test"}, format="json", secure=True)
        second = client.post(url, {"email": "second@example.test"}, format="json", secure=True)
    assert first.status_code == second.status_code == 202
    previous, current = first.data["challenge"], second.data["challenge"]
    assert previous != current
    assert client.delete(
        url, {"challenge": previous}, format="json", secure=True,
    ).status_code == 204
    assert client.get(url, secure=True).data["pending"]["challenge"] == current
    assert client.post(
        url + "confirm/", {"code": "123456", "challenge": previous}, format="json", secure=True,
    ).status_code == 400
    assert client.post(
        url + "confirm/", {"code": "123456"}, format="json", secure=True,
    ).status_code == 400
    assert AccountEmailChange.objects.get(user=user).attempts == 0
    with django_capture_on_commit_callbacks(execute=True):
        accepted = client.post(
            url + "confirm/", {"code": "123456", "challenge": current},
            format="json", secure=True,
        )
    assert accepted.status_code == 200
    assert accepted.data == {"email": "second@example.test"}
    assert client.post(
        url + "confirm/", {"code": "123456", "challenge": current}, format="json", secure=True,
    ).status_code == 400


@pytest.mark.django_db(transaction=True)
def test_concurrent_distinct_accounts_claim_same_email_once(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from django.db import connection, connections

    from apps.security import email_change_api

    if connection.vendor != "postgresql":
        pytest.skip("Requires PostgreSQL row-lock and unique-index semantics")
    monkeypatch.setattr(email_change_api, "_mail", lambda *args: None)
    target = "claimed@example.test"
    attempts = []
    url = "/control/v2/account/email-change/"
    monkeypatch.setattr(email_change_api.secrets, "randbelow", lambda _: 123456)
    for index in range(2):
        address = f"owner-{index}@example.test"
        user = User.objects.create_user(username=address, email=address)
        client, _ = _authed_client(user)
        cache.clear()
        result = client.post(url, {"email": target}, format="json", secure=True)
        assert result.status_code == 202
        attempts.append((client, result.data["challenge"]))
    barrier = Barrier(2)
    target_taken = email_change_api._target_taken

    def simultaneous_check(user, email):
        taken = target_taken(user, email)
        barrier.wait(timeout=10)
        return taken

    monkeypatch.setattr(email_change_api, "_target_taken", simultaneous_check)

    def confirm(attempt):
        client, challenge = attempt
        try:
            result = client.post(
                url + "confirm/", {"code": "123456", "challenge": challenge},
                format="json", secure=True,
            )
            return result.status_code
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(confirm, attempts)) == [200, 400]
    assert User.objects.filter(email=target, username=target).count() == 1
    assert not AccountEmailChange.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_concurrent_cancellation_and_confirmation_are_linearized(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from django.db import connection, connections

    if connection.vendor != "postgresql":
        pytest.skip("Requires PostgreSQL row-lock semantics")
    monkeypatch.setattr("apps.security.email_change_api._mail", lambda *args: None)
    monkeypatch.setattr("apps.security.email_change_api.secrets.randbelow", lambda _: 123456)
    old = "original@example.test"
    target = "changed@example.test"
    user = User.objects.create_user(username=old, email=old)
    client, _ = _authed_client(user)
    url = "/control/v2/account/email-change/"
    pending = client.post(url, {"email": target}, format="json", secure=True)
    generation = pending.data["challenge"]
    raw = client._credentials["HTTP_AUTHORIZATION"]
    barrier = Barrier(2)

    def execute(cancel):
        try:
            caller = APIClient()
            caller.credentials(HTTP_AUTHORIZATION=raw)
            barrier.wait(timeout=10)
            if cancel:
                return caller.delete(
                    url, {"challenge": generation}, format="json", secure=True,
                ).status_code
            return caller.post(
                url + "confirm/", {"code": "123456", "challenge": generation},
                format="json", secure=True,
            ).status_code
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        confirm, cancel = list(pool.map(execute, [False, True]))
    assert cancel == 204 and confirm in (200, 400)
    user.refresh_from_db()
    assert user.email == (target if confirm == 200 else old)
    assert not AccountEmailChange.objects.filter(user=user).exists()

def test_legacy_pending_is_not_advertised_or_confirmable():
    user = User.objects.create_user(username="original@example.test", email="original@example.test")
    client, session = _authed_client(user)
    pending = AccountEmailChange.objects.create(
        user=user, session=session, new_email="changed@example.test",
        code_digest=digest("123456"), expires_at=timezone.now() + timedelta(minutes=10),
    )
    url = "/control/v2/account/email-change/"
    assert client.get(url, secure=True).data == {"pending": None}
    assert client.post(
        url + "confirm/", {"code": "123456", "challenge": _generation(pending)},
        format="json", secure=True,
    ).status_code == 400
    assert not AccountEmailChange.objects.filter(user=user).exists()
    user.refresh_from_db()
    assert user.email == "original@example.test"


def test_read_discovery_and_cancellation_do_not_exhaust_code_budget(
    monkeypatch, django_capture_on_commit_callbacks,
):
    monkeypatch.setattr("apps.security.email_change_api._mail", lambda *args: None)
    monkeypatch.setattr("apps.security.email_change_api.secrets.randbelow", lambda _: 123456)
    user = User.objects.create_user(username="reader@example.test", email="reader@example.test")
    client, _ = _authed_client(user)
    url = "/control/v2/account/email-change/"
    for _ in range(12):
        assert client.get(url, secure=True).status_code == 200
        assert client.options(url, secure=True).status_code == 200
    with django_capture_on_commit_callbacks(execute=True):
        start = client.post(url, {"email": "changed@example.test"}, format="json", secure=True)
    assert start.status_code == 202
    assert client.delete(
        url, {"challenge": start.data["challenge"]}, format="json", secure=True,
    ).status_code == 204
    assert not AccountEmailChange.objects.filter(user=user).exists()


def test_new_saml_binding_blocks_pending_email_change(
    monkeypatch, django_capture_on_commit_callbacks,
):
    from apps.security.models import WorkspaceSAMLBinding, WorkspaceSAMLConfiguration

    monkeypatch.setattr("apps.security.email_change_api._mail", lambda *args: None)
    monkeypatch.setattr("apps.security.email_change_api.secrets.randbelow", lambda _: 123456)
    user = User.objects.create_user(username="member@example.test", email="member@example.test")
    client, _ = _authed_client(user)
    url = "/control/v2/account/email-change/"
    with django_capture_on_commit_callbacks(execute=True):
        start = client.post(url, {"email": "changed@example.test"}, format="json", secure=True)
    assert start.status_code == 202
    account = Account.objects.create(name="Enterprise fixture", slug="enterprise-fixture")
    member = AccountMembership.objects.create(
        user=user, account=account, role=AccountMembership.Role.DEVELOPER,
    )
    config = WorkspaceSAMLConfiguration.objects.create(account=account)
    WorkspaceSAMLBinding.objects.create(
        membership=member, configuration=config, configuration_revision=config.revision,
        trust_updated_at=config.updated_at, membership_updated_at=member.updated_at,
        subject_digest="a" * 64,
    )
    assert client.post(
        url + "confirm/", {"code": "123456", "challenge": start.data["challenge"]},
        format="json", secure=True,
    ).status_code == 403
    user.refresh_from_db()
    assert user.email == "member@example.test"
