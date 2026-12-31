"""Real signed WebAuthn fixture; no browser credentials or external IdP."""
import base64
import hashlib
import json
import time
from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4

import cbor2
import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from django.contrib.auth import get_user, get_user_model
from django.contrib.sessions.backends.db import SessionStore
from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.controlplane.models import AccountMembership, ControlToken, UserMFA
from apps.security.mfa import _decrypt, _encrypt, _totp
from apps.security.mfa_api import issue_api_challenge
from apps.security.models import RecoveryIdentity, RecoveryPasskey, RecoveryPasskeyChallenge
from apps.security.passwordless import digest
from apps.webhooks.models import Account

ORIGIN = "https://hookstride-dev.quarjoba.workers.dev"
RP = "hookstride-dev.quarjoba.workers.dev"
SECRET = "JBSWY3DPEHPK3PXP"
RECOVERY_CODE = "fixture-code-123456"
ROOT = "/control/v2/"


def b64(value):
    return base64.urlsafe_b64encode(value).decode().rstrip("=")


class Authenticator:
    """A deterministic protocol fixture using an ephemeral genuine ES256 signing key."""

    def __init__(self):
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.id = uuid4().bytes

    def _client(self, challenge, action, origin=ORIGIN, cross_origin=False):
        return json.dumps({
            "type": action, "challenge": challenge, "origin": origin,
            "crossOrigin": cross_origin,
        }, separators=(",", ":")).encode()

    def registration(self, options, *, origin=ORIGIN, uv=True, rp=RP):
        numbers = self.key.public_key().public_numbers()
        cose = cbor2.dumps({
            1: 2, 3: -7, -1: 1, -2: numbers.x.to_bytes(32, "big"),
            -3: numbers.y.to_bytes(32, "big"),
        })
        auth_data = (
            hashlib.sha256(rp.encode()).digest()
            + bytes([0x45 if uv else 0x41]) + (0).to_bytes(4, "big")
            + bytes(16) + len(self.id).to_bytes(2, "big") + self.id + cose
        )
        return {
            "id": b64(self.id), "rawId": b64(self.id), "type": "public-key",
            "response": {
                "clientDataJSON": b64(
                    self._client(options["challenge"], "webauthn.create", origin),
                ),
                "attestationObject": b64(cbor2.dumps({
                    "fmt": "none", "attStmt": {}, "authData": auth_data,
                })),
            },
        }

    def assertion(self, options, handle, *, count=1, origin=ORIGIN, uv=True, rp=RP,
                  cross_origin=False):
        raw = self._client(options["challenge"], "webauthn.get", origin, cross_origin)
        auth_data = (
            hashlib.sha256(rp.encode()).digest()
            + bytes([0x05 if uv else 0x01]) + count.to_bytes(4, "big")
        )
        signature = self.key.sign(
            auth_data + hashlib.sha256(raw).digest(), ec.ECDSA(hashes.SHA256()),
        )
        return {
            "id": b64(self.id), "rawId": b64(self.id), "type": "public-key",
            "response": {"clientDataJSON": b64(raw), "authenticatorData": b64(auth_data),
                         "signature": b64(signature), "userHandle": b64(handle)},
        }


@override_settings(
                   HOOKSTRIDE_FRONTEND_ORIGIN=ORIGIN)
class BackupPasskeyRecoveryTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = get_user_model().objects.create_user(
            username="owner@example.invalid", email="owner@example.invalid",
        )
        account = Account.objects.create(name="Recovery fixture", slug="recovery-fixture")
        AccountMembership.objects.create(user=self.user, account=account, role="owner")
        self.device = UserMFA.objects.create(
            user=self.user, encrypted_secret=_encrypt(SECRET), confirmed_at=timezone.now(),
            recovery_digests=[digest("mfa-recovery:" + RECOVERY_CODE)],
        )
        self.token, raw = ControlToken.issue(
            user=self.user, name="Dashboard session", mfa_verified=True,
            expires_at=timezone.now() + timedelta(hours=1),
        )
        self.management, _ = ControlToken.issue(
            user=self.user, name="Management fixture", mfa_verified=True,
            expires_at=timezone.now() + timedelta(hours=1),
        )
        self.control = APIClient()
        self.control.credentials(HTTP_AUTHORIZATION=f"Bearer {raw}")
        self.anonymous = APIClient()
        self.authenticator = Authenticator()

    def post(self, client, path, data):
        return client.post(ROOT + path, data, format="json", secure=True)

    def start_registration(self):
        result = self.post(self.control, "security/authenticator/backup-passkeys/start/",
                           {"code": RECOVERY_CODE})
        self.assertEqual(result.status_code, 200, result.data)
        self.assertEqual(result.data["publicKey"]["rp"]["id"], RP)
        self.assertEqual(result.data["publicKey"]["authenticatorSelection"]["userVerification"],
                         "required")
        return result.data

    def register(self):
        start = self.start_registration()
        result = self.post(self.control, "security/authenticator/backup-passkeys/complete/", {
            "proof_id": start["proof_id"],
            "credential": self.authenticator.registration(start["publicKey"]),
        })
        self.assertEqual(result.status_code, 201, result.data)
        self.assertEqual(result["Cache-Control"], "private, no-store")
        self.identity = RecoveryIdentity.objects.get(user=self.user)
        return RecoveryPasskey.objects.get(identity=self.identity)

    def begin_recovery(self, challenge):
        result = self.post(self.anonymous, "auth/mfa/recovery/passkey/start/",
                           {"challenge": challenge})
        self.assertEqual(result.status_code, 200, result.data)
        return result.data

    def verify(self, challenge, start, assertion):
        return self.post(self.anonymous, "auth/mfa/recovery/passkey/verify/", {
            "challenge": challenge, "proof_id": start["proof_id"], "credential": assertion,
        })

    def test_real_verified_passkey_requires_replacement_totp_and_revokes_old_sessions(self):
        key = self.register()
        legacy_client = Client()
        legacy_client.force_login(self.user)
        old_session = legacy_client.session
        other_client = Client()
        other_client.force_login(get_user_model().objects.create_user("other-session"))
        other_session = other_client.session
        self.assertEqual(legacy_client.session["hookstride_recovery_epoch"], "unrecovered")
        challenge = issue_api_challenge(self.user, login_method="email_code")
        availability = self.post(self.anonymous, "auth/mfa/recovery/passkey/status/", {
            "challenge": challenge,
        })
        self.assertEqual(availability.status_code, 200)
        self.assertEqual(availability.data, {"available": True})
        stale = issue_api_challenge(self.user, login_method="email_code")
        start = self.begin_recovery(challenge)
        assertion = self.authenticator.assertion(start["publicKey"], self.identity.handle.bytes)
        verified = self.verify(challenge, start, assertion)
        self.assertEqual(verified.status_code, 200, verified.data)
        self.assertNotIn("token", verified.data)
        self.assertEqual(self.verify(challenge, start, assertion).status_code, 400)
        self.token.refresh_from_db()
        self.device.refresh_from_db()
        self.assertTrue(self.token.is_active)
        # The secret ciphertext remains the original until the replacement TOTP verifies.
        self.assertEqual(_decrypt(self.device.encrypted_secret), SECRET)
        new_secret = verified.data["secret"]
        counter = int(time.time()) // 30
        valid_codes = {_totp(new_secret, value) for value in range(counter-2, counter+3)}
        wrong_code = next(f"{value:06}" for value in range(10) if f"{value:06}" not in valid_codes)
        wrong = self.post(self.anonymous, "auth/mfa/recovery/reenroll/", {
            "challenge": challenge, "proof_id": verified.data["proof_id"], "code": wrong_code,
        })
        self.assertEqual(wrong.status_code, 400)
        self.token.refresh_from_db()
        self.assertTrue(self.token.is_active)
        completed = self.post(self.anonymous, "auth/mfa/recovery/reenroll/", {
            "challenge": challenge, "proof_id": verified.data["proof_id"],
            "code": _totp(new_secret, int(time.time()) // 30),
        })
        self.assertEqual(completed.status_code, 200, completed.data)
        self.assertTrue(completed.data["sign_in_again"])
        self.assertEqual(len(completed.data["recovery_codes"]), 10)
        self.assertNotIn("token", completed.data)
        self.token.refresh_from_db()
        self.management.refresh_from_db()
        self.device.refresh_from_db()
        key.refresh_from_db()
        self.assertFalse(self.token.is_active)
        self.assertFalse(self.management.is_active)
        self.assertFalse(old_session.exists(old_session.session_key))
        self.assertTrue(other_session.exists(other_session.session_key))
        # Exercise the old runtime's standard session authentication directly,
        # without the new recovery-generation middleware.
        legacy_request = SimpleNamespace(session=SessionStore(session_key=old_session.session_key))
        self.assertFalse(get_user(legacy_request).is_authenticated)
        other_request = SimpleNamespace(session=SessionStore(session_key=other_session.session_key))
        self.assertTrue(get_user(other_request).is_authenticated)
        legacy_client.get("/app/", secure=True)
        self.assertNotIn("_auth_user_id", legacy_client.session)
        self.assertEqual(_decrypt(self.device.encrypted_secret), new_secret)
        self.assertFalse(self.device.enrollment_deferred)
        self.assertEqual(key.sign_count, 1)
        self.assertFalse(RecoveryPasskeyChallenge.objects.exclude(
            pending_encrypted_secret="",
        ).exists())
        old = self.post(self.anonymous, "auth/mfa/complete/", {
            "challenge": stale, "code": _totp(new_secret, int(time.time()) // 30 + 1),
        })
        self.assertEqual(old.status_code, 400)
        fresh = issue_api_challenge(self.user, login_method="email_code")
        sign_in = self.post(self.anonymous, "auth/mfa/complete/", {
            "challenge": fresh, "code": _totp(new_secret, int(time.time()) // 30 + 1),
        })
        self.assertEqual(sign_in.status_code, 200, sign_in.data)

    def test_registration_denies_wrong_origin_and_reused_proof(self):
        start = self.start_registration()
        path = "security/authenticator/backup-passkeys/complete/"
        invalid = self.authenticator.registration(start["publicKey"], origin="https://example.com")
        self.assertEqual(self.post(self.control, path, {
            "proof_id":start["proof_id"], "credential":invalid,
        }).status_code, 400)
        self.assertEqual(self.post(self.control, path, {
            "proof_id":start["proof_id"],
            "credential":self.authenticator.registration(start["publicKey"]),
        }).status_code, 400)
        self.assertFalse(RecoveryPasskey.objects.exists())

    def test_assertion_rejects_wrong_scope_uv_rp_origin_and_replay(self):
        self.register()
        for params in ({"uv":False}, {"rp":"example.com"}, {"origin":"https://example.com"},
                       {"cross_origin":True}):
            with self.subTest(params=params):
                challenge = issue_api_challenge(self.user, login_method="email_code")
                start = self.begin_recovery(challenge)
                assertion = self.authenticator.assertion(
                    start["publicKey"], self.identity.handle.bytes, **params,
                )
                self.assertEqual(self.verify(challenge, start, assertion).status_code, 400)
                valid = self.authenticator.assertion(start["publicKey"], self.identity.handle.bytes)
                self.assertEqual(self.verify(challenge, start, valid).status_code, 400)
        self.assertEqual(RecoveryPasskey.objects.get().sign_count, 0)
        self.token.refresh_from_db()
        self.assertTrue(self.token.is_active)

    @override_settings(DASHBOARD_OPTIONAL_MFA=True)
    def test_intentional_mfa_disable_revokes_backup_passkey_and_pending_proofs(self):
        credential = self.register()
        challenge = issue_api_challenge(self.user, login_method="email_code")
        self.begin_recovery(challenge)
        result = self.post(self.control, "security/authenticator/disable/", {
            "code": _totp(SECRET, int(time.time()) // 30),
        })
        self.assertEqual(result.status_code, 200, result.data)
        credential.refresh_from_db()
        self.assertIsNotNone(credential.revoked_at)
        self.assertFalse(RecoveryPasskeyChallenge.objects.filter(
            consumed_at__isnull=True,
        ).exists())

    @override_settings(ROOT_URLCONF="config.api_urls")
    def test_api_only_listing_does_not_consume_registration_quota(self):
        for _ in range(6):
            response = self.control.get(ROOT + "security/authenticator/backup-passkeys/",
                                        secure=True)
            self.assertEqual(response.status_code, 200)
        self.register()

    def test_settings_proof_is_not_a_login_challenge(self):
        challenge = issue_api_challenge(self.user, settings_session=self.token)
        response = self.post(self.anonymous, "auth/mfa/recovery/passkey/start/",
                             {"challenge": challenge})
        self.assertEqual(response.status_code, 400)

    def test_insecure_origin_and_no_session_or_first_factor_do_not_admit(self):
        response = self.post(self.anonymous, "security/authenticator/backup-passkeys/start/",
                             {"code": RECOVERY_CODE})
        self.assertIn(response.status_code, (401,403))
        response = self.post(self.anonymous, "auth/mfa/recovery/passkey/start/",
                             {"challenge": "x" * 43})
        self.assertEqual(response.status_code, 400)
        with self.settings(HOOKSTRIDE_FRONTEND_ORIGIN="http://invalid.example"):
            response = self.post(self.control, "security/authenticator/backup-passkeys/start/",
                                 {"code": RECOVERY_CODE})
            self.assertEqual(response.status_code, 403)

    def test_cross_account_first_factor_and_counter_rollback_do_not_admit(self):
        key = self.register()
        owner_challenge = issue_api_challenge(self.user, login_method="email_code")
        other = get_user_model().objects.create_user(
            username="other@example.invalid", email="other@example.invalid",
        )
        UserMFA.objects.create(user=other, encrypted_secret=_encrypt(SECRET),
                               confirmed_at=timezone.now())
        other_challenge = issue_api_challenge(other, login_method="email_code")
        start = self.begin_recovery(owner_challenge)
        assertion = self.authenticator.assertion(start["publicKey"], self.identity.handle.bytes)
        self.assertEqual(self.verify(other_challenge, start, assertion).status_code, 400)
        self.assertEqual(self.verify(owner_challenge, start, assertion).status_code, 200)
        next_challenge = issue_api_challenge(self.user, login_method="email_code")
        next_proof = self.begin_recovery(next_challenge)
        rollback = self.authenticator.assertion(
            next_proof["publicKey"], self.identity.handle.bytes, count=1,
        )
        self.assertEqual(self.verify(next_challenge, next_proof, rollback).status_code, 400)
        key.refresh_from_db()
        self.token.refresh_from_db()
        self.assertEqual(key.sign_count, 1)
        self.assertTrue(self.token.is_active)


@pytest.mark.django_db(transaction=True)
@override_settings(
                   HOOKSTRIDE_FRONTEND_ORIGIN=ORIGIN)
def test_concurrent_passkey_assertion_is_single_use():
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from django.db import close_old_connections, connection

    if connection.vendor != "postgresql":
        pytest.skip("PostgreSQL required for actual concurrent proof locks")

    fixture = BackupPasskeyRecoveryTests(
        methodName="test_real_verified_passkey_requires_replacement_totp_and_revokes_old_sessions",
    )
    fixture.setUp()
    key = fixture.register()
    challenge = issue_api_challenge(fixture.user, login_method="email_code")
    proof = fixture.begin_recovery(challenge)
    assertion = fixture.authenticator.assertion(proof["publicKey"], fixture.identity.handle.bytes)
    gate = Barrier(2)

    def submit():
        close_old_connections()
        gate.wait(timeout=10)
        try:
            response = fixture.post(APIClient(), "auth/mfa/recovery/passkey/verify/", {
                "challenge": challenge, "proof_id": proof["proof_id"], "credential": assertion,
            })
            return response.status_code
        finally:
            connection.close()

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(lambda _: submit(), range(2)))
    assert sorted(results) == [200, 400]
    key.refresh_from_db()
    fixture.token.refresh_from_db()
    assert key.sign_count == 1 and fixture.token.is_active
    assert RecoveryPasskeyChallenge.objects.filter(
        identity=fixture.identity, kind=RecoveryPasskeyChallenge.Kind.REENROLL,
        consumed_at__isnull=True,
    ).count() == 1
