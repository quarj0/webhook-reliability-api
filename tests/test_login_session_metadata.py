"""Regression tests for metadata provenance, attestation, and retention."""

import json
import re
from datetime import timedelta
from unittest.mock import patch

import pytest
from django.core.cache import cache
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.controlplane.base import User, _issue_control_token
from apps.controlplane.models import AccountMembership, ControlToken
from apps.security.login_metadata_api import metadata_signature
from apps.security.session_metadata import device_hint
from apps.security.tasks import prune_login_metadata
from apps.webhooks.models import Account

URL = "/control/v2/security/sessions/"
ATTEST = URL + "metadata/"
KEY = "only-a-test-key-at-least-32-characters"
UA = "Mozilla/5.0 (Windows NT 10.0) AppleWebKit/537.36 Chrome/130.0 Safari/537.36"


def client_for(raw):
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION="Bearer " + raw)
    return client


@pytest.fixture
def session(db):
    user = User.objects.create_user(username="metadata@example.test", email="metadata@example.test")
    token, raw = _issue_control_token(user)
    return user, token, raw


def signed_post(client, token_hash, *, ip="1.1.1.1", ua=UA, age=0, secret=KEY):
    body = json.dumps({
        "timestamp": int(timezone.now().timestamp()) - age, "ip": ip, "user_agent": ua,
    }, separators=(",", ":")).encode()
    return client.post(
        ATTEST, body, content_type="application/json",
        HTTP_X_HOOKSTRIDE_LOGIN_METADATA_SIGNATURE=metadata_signature(secret, token_hash, body),
    )


@override_settings(HOOKSTRIDE_LOGIN_METADATA_SECRET=KEY)
def test_attestation_belongs_to_new_login_and_cannot_overwrite(session):
    user, token, raw = session
    client = client_for(raw)
    assert signed_post(client, token.token_hash).status_code == 204
    row = client.get(URL).json()["sessions"][0]
    assert row["ip"] == "1.1.1.1"
    assert row["device"] == "Chrome on Windows"
    assert row["metadata_source"] == "frontend_edge"
    assert UA not in json.dumps(row)
    assert token.token_hash not in json.dumps(row)
    assert signed_post(client, token.token_hash, ip="8.8.8.8").status_code == 204
    token.refresh_from_db()
    assert token.login_ip == "1.1.1.1"
    another, other_raw = _issue_control_token(user)
    assert signed_post(client_for(other_raw), token.token_hash).status_code == 403
    another.refresh_from_db()
    assert another.login_ip is None


@override_settings(HOOKSTRIDE_LOGIN_METADATA_SECRET=KEY)
def test_reject_stale_forged_missing_and_invalid_metadata(session):
    _, token, raw = session
    client = client_for(raw)
    assert client.post(ATTEST, {}, format="json").status_code == 403
    assert signed_post(client, token.token_hash, secret="incorrect").status_code == 403
    assert signed_post(client, token.token_hash, age=121).status_code == 403
    assert signed_post(client, token.token_hash, age=-31).status_code == 403
    assert signed_post(client, token.token_hash, ip="fe80::1%eth0").status_code == 400
    assert signed_post(client, token.token_hash, ua="hello\nworld").status_code == 400
    token.refresh_from_db()
    assert token.login_metadata_source is None


@override_settings(HOOKSTRIDE_LOGIN_METADATA_SECRET=KEY)
def test_old_sessions_and_management_cannot_receive_attestation(session):
    user, token, raw = session
    ControlToken.objects.filter(pk=token.pk).update(
        created_at=timezone.now() - timedelta(minutes=6),
    )
    assert signed_post(client_for(raw), token.token_hash).status_code == 403
    management, secret = _issue_control_token(user, name="Management API access")
    assert signed_post(client_for(secret), management.token_hash).status_code == 403


@override_settings(TRUSTED_PROXY_CIDRS=[])
def test_actual_passwordless_login_captures_api_peer_not_spoofed_header(session):
    user, _, _ = session
    account = Account.objects.create(name="Metadata", slug="metadata")
    AccountMembership.objects.create(
        account=account, user=user, role=AccountMembership.Role.DEVELOPER,
    )
    cache.clear()
    client = APIClient()
    with patch("apps.controlplane.passwordless._mail") as sent:
        start = client.post(
            "/control/v2/auth/email/start/", {"email": user.email}, format="json", secure=True,
        )
    assert start.status_code == 200, start.data
    code = re.search(r"code is ([0-9]{8})\b", sent.call_args.args[2]).group(1)
    verify = client.post(
        "/control/v2/auth/email/verify/",
        {"challenge": start.data["challenge"], "code": code}, format="json", secure=True,
        REMOTE_ADDR="192.0.2.15", HTTP_X_FORWARDED_FOR="198.51.100.9",
        HTTP_CF_CONNECTING_IP="198.51.100.10", HTTP_USER_AGENT=UA,
    )
    assert verify.status_code == 200, verify.data
    raw = verify.data["token"]
    token = ControlToken.objects.get(prefix=raw.split("_", 2)[1])
    assert token.login_ip == "192.0.2.15"
    assert token.login_device == "Chrome on Windows"
    assert token.login_metadata_source == "api_peer"
    assert client_for(raw).get(URL).json()["sessions"][0]["ip"] is None


@override_settings(HOOKSTRIDE_LOGIN_METADATA_SECRET=KEY)
def test_revocation_and_prune_clear_metadata_without_deleting_credentials(session):
    user, token, raw = session
    client = client_for(raw)
    assert signed_post(client, token.token_hash).status_code == 204
    token.refresh_from_db()
    token.revoke()
    assert token.login_ip is None
    expired, _ = _issue_control_token(user)
    ControlToken.objects.filter(pk=expired.pk).update(
        expires_at=timezone.now() - timedelta(seconds=1),
        login_ip="203.0.113.10", login_device="Safari", login_metadata_source="frontend_edge",
    )
    active, _ = _issue_control_token(user)
    ControlToken.objects.filter(pk=active.pk).update(
        login_ip="203.0.113.11", login_device="Safari", login_metadata_source="frontend_edge",
    )
    assert prune_login_metadata.run() == 1
    expired.refresh_from_db()
    active.refresh_from_db()
    assert expired.login_ip is None and expired.login_metadata_source is None
    assert active.login_ip == "203.0.113.11"


def test_device_hint_is_coarse_and_bounded():
    assert device_hint("Mozilla/5.0 (iPhone) CriOS/130 Safari/537.36") == "Chrome on iOS/iPadOS"
    assert device_hint("Mozilla/5.0 (Linux; Android 14) Chrome/130 EdgA/130") == "Edge on Android"
    assert device_hint("injected\nChrome/130") is None
    assert device_hint("Chrome/130" * 100) is None
    assert device_hint("custom agent") is None


@pytest.mark.parametrize("ip", ["10.0.8.7", "203.0.113.8", "224.0.0.1",
                                  "2a06:98c0:3600::103", "::ffff:192.168.1.1"])
@override_settings(HOOKSTRIDE_LOGIN_METADATA_SECRET=KEY)
def test_non_public_attestation_and_historical_ip_are_hidden(session, ip):
    _, token, raw = session
    client = client_for(raw)
    assert signed_post(client, token.token_hash, ip=ip).status_code == 204
    token.refresh_from_db()
    assert token.login_ip is None
    assert client.get(URL).json()["sessions"][0]["ip"] is None
    ControlToken.objects.filter(pk=token.pk).update(login_ip=ip)
    assert client.get(URL).json()["sessions"][0]["ip"] is None


def test_public_api_peer_is_not_disclosed_as_visitor(session):
    _, token, raw = session
    ControlToken.objects.filter(pk=token.pk).update(
        login_ip="8.8.8.8", login_metadata_source="api_peer",
    )
    assert client_for(raw).get(URL).json()["sessions"][0]["ip"] is None
