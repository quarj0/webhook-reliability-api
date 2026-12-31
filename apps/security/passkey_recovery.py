"""Backup passkey proofs never issue a login token or disable an existing factor.

Only a verified replacement authenticator commits recovery; the previous MFA
remains enabled until then, including throughout mixed-version deployment.
"""
import base64
import hmac
import json
import os
import secrets
import time
import uuid
from datetime import timedelta
from urllib.parse import quote, urlsplit

from django.conf import settings
from django.contrib.auth import SESSION_KEY, get_user_model
from django.contrib.sessions.models import Session
from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView
from webauthn import (
    generate_authentication_options,
    generate_registration_options,
    verify_authentication_response,
    verify_registration_response,
)
from webauthn.helpers import base64url_to_bytes, options_to_json
from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.controlplane.models import AccountMembership, ControlToken, UserMFA, WorkspaceAuditEvent
from apps.security.mfa import _decrypt, _encrypt, _totp, check_code
from apps.security.mfa_api import (
    CHALLENGE_SECONDS,
    MAX_MFA_ATTEMPTS,
    _challenge_current,
    _challenge_user,
)
from apps.security.models import (
    RecoveryIdentity,
    RecoveryPasskey,
    RecoveryPasskeyChallenge,
    WorkspaceSAMLHandoff,
)
from apps.security.passwordless import digest, require_secure_transport

MAX_PASSKEYS = 5
PROOF_MINUTES = 5
ERROR = "Backup passkey recovery could not be verified."


def _rp():
    try:
        origin = urlsplit(settings.HOOKSTRIDE_FRONTEND_ORIGIN)
        if (origin.scheme != "https" or not origin.hostname or origin.port not in (None, 443)
                or origin.username or origin.password or origin.path.rstrip("/")
                or origin.query or origin.fragment):
            raise ValueError
        canonical = "https://" + origin.hostname
        if canonical != settings.HOOKSTRIDE_FRONTEND_ORIGIN:
            raise ValueError
        return origin.hostname, canonical
    except (AttributeError, TypeError, ValueError):
        raise PermissionDenied("Backup passkey recovery is unavailable.") from None


def _reply(value, status=200):
    response = Response(value, status=status)
    response["Cache-Control"] = "private, no-store"
    return response


def _invalid():
    # Return a generic response instead of raising after marking proof consumed.
    return _reply({"detail": ERROR}, 400)


def _revoke_browser_sessions(user, now):
    # Old replicas do not enforce recovery_epoch. Invalidate their database
    # sessions in the recovery transaction, including non-admin sessions.
    if settings.SESSION_ENGINE != "django.contrib.sessions.backends.db":
        raise PermissionDenied("Session revocation is unavailable.")
    active = Session.objects.filter(expire_date__gt=now)
    keys = []
    for row in active.iterator(chunk_size=256):
        if row.get_decoded().get(SESSION_KEY) == str(user.pk):
            keys.append(row.pk)
            if len(keys) == 256:
                Session.objects.filter(pk__in=keys).delete()
                keys.clear()
    if keys:
        Session.objects.filter(pk__in=keys).delete()


def _locked_user(user):
    row = get_user_model().objects.select_for_update().filter(pk=user.pk, is_active=True).first()
    # Staff and system operators require a separate privileged recovery policy.
    if not row or row.is_staff or row.is_superuser:
        raise PermissionDenied("Backup passkey recovery is unavailable.")
    device = UserMFA.objects.select_for_update().filter(
        user=row, confirmed_at__isnull=False,
    ).first()
    if not device:
        raise ValidationError(ERROR)
    return row, device


def _dashboard_session(request, user):
    token = ControlToken.objects.select_for_update().filter(
        pk=request.auth.pk, user=user, name="Dashboard session", is_active=True,
        revoked_at__isnull=True, expires_at__gt=timezone.now(),
        mfa_verified_at__isnull=False,
    ).first()
    if not token or getattr(request.auth, "saml_account_id", None):
        raise PermissionDenied("A current locally MFA-verified dashboard session is required.")
    return token


def _active_keys(identity, rp, origin):
    return RecoveryPasskey.objects.filter(
        identity=identity, rp_id=rp, origin=origin, revoked_at__isnull=True,
    )


def _new_challenge(identity, device, kind, rp, origin, **kwargs):
    return RecoveryPasskeyChallenge.objects.create(
        identity=identity, kind=kind, mfa_confirmed_at=device.confirmed_at,
        rp_id=rp, origin=origin, challenge=os.urandom(32),
        expires_at=timezone.now() + timedelta(minutes=PROOF_MINUTES), **kwargs,
    )


def _proof(identifier, identity, device, kind, rp, origin, **scope):
    return RecoveryPasskeyChallenge.objects.select_for_update().filter(
        id=identifier, identity=identity, kind=kind, mfa_confirmed_at=device.confirmed_at,
        rp_id=rp, origin=origin, expires_at__gt=timezone.now(), consumed_at__isnull=True,
        **scope,
    ).first()


def _client_data_same_origin(credential):
    def unique_object(pairs):
        result = {}
        for name, value in pairs:
            if name in result:
                raise ValueError("Duplicate client data property")
            result[name] = value
        return result

    raw = base64url_to_bytes(credential["response"]["clientDataJSON"])
    data = json.loads(raw, object_pairs_hook=unique_object)
    return (
        isinstance(data, dict) and data.get("crossOrigin", False) is False
        and "topOrigin" not in data
    )


def _consume(proof):
    proof.consumed_at = timezone.now()
    proof.pending_encrypted_secret = ""
    proof.save(update_fields=["consumed_at", "pending_encrypted_secret"])


def _audit(user, action):
    for account in AccountMembership.objects.filter(
        user=user, is_active=True, account__is_active=True,
    ).values_list("account_id", flat=True).distinct():
        WorkspaceAuditEvent.objects.create(
            account_id=account, actor=user, action=action, subject=str(user.pk),
        )


class BackupPasskeyFactorInput(serializers.Serializer):
    code = serializers.CharField(min_length=6, max_length=32)


class BackupPasskeyRegistrationInput(serializers.Serializer):
    proof_id = serializers.UUIDField()
    credential = serializers.JSONField()

    def validate_credential(self, value):
        if not isinstance(value, dict) or len(json.dumps(value)) > 64 * 1024:
            raise serializers.ValidationError(ERROR)
        return value


class BackupPasskeyLoginProofInput(serializers.Serializer):
    challenge = serializers.CharField(min_length=32, max_length=128)


class BackupPasskeyAssertionInput(BackupPasskeyRegistrationInput, BackupPasskeyLoginProofInput):
    pass


class BackupPasskeyReenrollInput(BackupPasskeyLoginProofInput):
    proof_id = serializers.UUIDField()
    code = serializers.RegexField(r"^[0-9]{6}$")


def _validated(serializer, request):
    value = serializer(data=request.data)
    value.is_valid(raise_exception=True)
    return value.validated_data


def _login(request, data, *, attempt=False):
    require_secure_transport(request._request)
    user, key, attempts = _challenge_user(data["challenge"])
    user, device = _locked_user(user)
    if cache.get(key) != str(user.pk) or not _challenge_current(key, user, lock=True):
        raise ValidationError(ERROR)
    if attempt and (
        not cache.add(attempts, 1, timeout=CHALLENGE_SECONDS)
        and cache.incr(attempts) > MAX_MFA_ATTEMPTS
    ):
        cache.delete(key)
        raise ValidationError(ERROR)
    return user, device, key


class BackupPasskeyThrottle(ScopedRateThrottle):
    THROTTLE_RATES = {
        **ScopedRateThrottle.THROTTLE_RATES,
        "backup_passkey_list": "60/hour",
        "backup_passkey_complete": "15/hour",
    }


class RecoveryDashboardView(ControlPlaneAuthenticatedView):
    throttle_scope = "mfa_rotation"
    throttle_classes = [BackupPasskeyThrottle]

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "private, no-store"
        return response


class RecoveryPasskeysView(RecoveryDashboardView):
    throttle_scope = "backup_passkey_list"

    @extend_schema(responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        rp, origin = _rp()
        with transaction.atomic():
            user, _device = _locked_user(request.user)
            _dashboard_session(request, user)
            identity = RecoveryIdentity.objects.filter(user=user).first()
            keys = (
                _active_keys(identity, rp, origin) if identity else RecoveryPasskey.objects.none()
            )
            return _reply({"passkeys": [
                {"id": str(row.pk), "created_at": row.created_at, "last_used_at": row.last_used_at}
                for row in keys
            ]})


class RecoveryRegistrationStartView(RecoveryDashboardView):
    @extend_schema(request=BackupPasskeyFactorInput, responses={200: OpenApiTypes.OBJECT})
    @transaction.atomic
    def post(self, request):
        rp, origin = _rp()
        require_secure_transport(request._request)
        data = _validated(BackupPasskeyFactorInput, request)
        user, device = _locked_user(request.user)
        token = _dashboard_session(request, user)
        check_code(user, data["code"])
        identity, _ = RecoveryIdentity.objects.get_or_create(user=user)
        keys = list(_active_keys(identity, rp, origin))
        if len(keys) >= MAX_PASSKEYS:
            raise ValidationError("Revoke a backup passkey before adding another.")
        RecoveryPasskeyChallenge.objects.filter(
            identity=identity, kind=RecoveryPasskeyChallenge.Kind.REGISTER,
            token=token, consumed_at__isnull=True,
        ).update(consumed_at=timezone.now())
        proof = _new_challenge(
            identity, device, RecoveryPasskeyChallenge.Kind.REGISTER, rp, origin, token=token,
        )
        options = generate_registration_options(
            rp_id=rp, rp_name="Hookstride", user_name=user.email or user.get_username(),
            user_id=identity.handle.bytes, challenge=bytes(proof.challenge),
            authenticator_selection=AuthenticatorSelectionCriteria(
                resident_key=ResidentKeyRequirement.PREFERRED,
                user_verification=UserVerificationRequirement.REQUIRED,
            ),
            exclude_credentials=[
                PublicKeyCredentialDescriptor(id=bytes(row.credential_id)) for row in keys
            ],
        )
        return _reply({
            "proof_id": str(proof.pk), "publicKey": json.loads(options_to_json(options)),
        })


class RecoveryRegistrationCompleteView(RecoveryDashboardView):
    throttle_scope = "backup_passkey_complete"

    @extend_schema(request=BackupPasskeyRegistrationInput, responses={201: OpenApiTypes.OBJECT})
    @transaction.atomic
    def post(self, request):
        rp, origin = _rp()
        require_secure_transport(request._request)
        data = _validated(BackupPasskeyRegistrationInput, request)
        user, device = _locked_user(request.user)
        token = _dashboard_session(request, user)
        identity = RecoveryIdentity.objects.filter(user=user).first()
        if not identity:
            return _invalid()
        proof = _proof(data["proof_id"], identity, device, RecoveryPasskeyChallenge.Kind.REGISTER,
                       rp, origin, token=token)
        if not proof:
            return _invalid()
        _consume(proof)
        try:
            if not _client_data_same_origin(data["credential"]):
                return _invalid()
            result = verify_registration_response(
                credential=data["credential"], expected_challenge=bytes(proof.challenge),
                expected_rp_id=rp, expected_origin=origin, require_user_verification=True,
            )
            if not (0 < len(result.credential_id) <= 1024
                    and 0 < len(result.credential_public_key) <= 4096
                    and _active_keys(identity, rp, origin).count() < MAX_PASSKEYS):
                return _invalid()
            with transaction.atomic():
                row = RecoveryPasskey.objects.create(
                    identity=identity, credential_id=result.credential_id,
                    public_key=result.credential_public_key, sign_count=result.sign_count,
                    rp_id=rp, origin=origin,
                )
        except (IntegrityError, ValueError, TypeError, KeyError):
            return _invalid()
        except Exception:
            # Library rejects malformed signatures/CBOR; never expose proof contents.
            return _invalid()
        _audit(user, "mfa.backup_passkey_registered")
        return _reply({"id": str(row.pk)}, 201)


class RecoveryPasskeyRevokeView(RecoveryDashboardView):
    @extend_schema(request=BackupPasskeyFactorInput, responses={200: OpenApiTypes.OBJECT})
    @transaction.atomic
    def post(self, request, passkey_id):
        rp, origin = _rp()
        require_secure_transport(request._request)
        data = _validated(BackupPasskeyFactorInput, request)
        user, _device = _locked_user(request.user)
        _dashboard_session(request, user)
        identity = RecoveryIdentity.objects.filter(user=user).first()
        row = _active_keys(identity, rp, origin).select_for_update().filter(pk=passkey_id).first()
        if not row:
            return _invalid()
        check_code(user, data["code"])
        row.revoked_at = timezone.now()
        row.save(update_fields=["revoked_at"])
        _audit(user, "mfa.backup_passkey_revoked")
        return _reply({"revoked": True})


class RecoveryLoginView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_scope = "control_auth"

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "private, no-store"
        return response


class RecoveryAvailabilityView(RecoveryLoginView):
    @extend_schema(request=BackupPasskeyLoginProofInput, responses={200: OpenApiTypes.OBJECT})
    @transaction.atomic
    def post(self, request):
        rp, origin = _rp()
        data = _validated(BackupPasskeyLoginProofInput, request)
        user, _device, _key = _login(request, data)
        identity = RecoveryIdentity.objects.filter(user=user).first()
        return _reply({"available": bool(identity and _active_keys(identity, rp, origin).exists())})


class RecoveryAssertionStartView(RecoveryLoginView):
    @extend_schema(request=BackupPasskeyLoginProofInput, responses={200: OpenApiTypes.OBJECT})
    @transaction.atomic
    def post(self, request):
        rp, origin = _rp()
        data = _validated(BackupPasskeyLoginProofInput, request)
        user, device, key = _login(request, data, attempt=True)
        identity = RecoveryIdentity.objects.filter(user=user).first()
        keys = list(_active_keys(identity, rp, origin)) if identity else []
        if not keys:
            return _invalid()
        RecoveryPasskeyChallenge.objects.filter(
            identity=identity, kind=RecoveryPasskeyChallenge.Kind.ASSERT,
            login_challenge_key=key, consumed_at__isnull=True,
        ).update(consumed_at=timezone.now())
        proof = _new_challenge(
            identity, device, RecoveryPasskeyChallenge.Kind.ASSERT, rp, origin,
            login_challenge_key=key,
        )
        options = generate_authentication_options(
            rp_id=rp, challenge=bytes(proof.challenge),
            user_verification=UserVerificationRequirement.REQUIRED,
            allow_credentials=[
                PublicKeyCredentialDescriptor(id=bytes(row.credential_id)) for row in keys
            ],
        )
        return _reply({
            "proof_id": str(proof.pk), "publicKey": json.loads(options_to_json(options)),
        })


class RecoveryAssertionCompleteView(RecoveryLoginView):
    @extend_schema(request=BackupPasskeyAssertionInput, responses={200: OpenApiTypes.OBJECT})
    @transaction.atomic
    def post(self, request):
        rp, origin = _rp()
        data = _validated(BackupPasskeyAssertionInput, request)
        user, device, key = _login(request, data)
        identity = RecoveryIdentity.objects.filter(user=user).first()
        if not identity:
            return _invalid()
        proof = _proof(
            data["proof_id"], identity, device, RecoveryPasskeyChallenge.Kind.ASSERT,
            rp, origin, login_challenge_key=key,
        )
        if not proof:
            return _invalid()
        _consume(proof)
        try:
            response = data["credential"]
            if not _client_data_same_origin(response):
                return _invalid()
            raw_id = base64url_to_bytes(response["rawId"])
            if not 0 < len(raw_id) <= 1024:
                return _invalid()
            handle = response["response"].get("userHandle")
            if handle is not None and base64url_to_bytes(handle) != identity.handle.bytes:
                return _invalid()
            credential = _active_keys(identity, rp, origin).select_for_update().filter(
                credential_id=raw_id,
            ).first()
            if not credential:
                return _invalid()
            result = verify_authentication_response(
                credential=response, expected_challenge=bytes(proof.challenge),
                expected_rp_id=rp, expected_origin=origin,
                credential_public_key=bytes(credential.public_key),
                credential_current_sign_count=credential.sign_count,
                require_user_verification=True,
            )
            if result.credential_id != bytes(credential.credential_id):
                return _invalid()
        except Exception:
            return _invalid()
        credential.sign_count = result.new_sign_count
        credential.last_used_at = timezone.now()
        credential.save(update_fields=["sign_count", "last_used_at"])
        # Do not remove or change the existing authenticator yet. The next
        # endpoint verifies possession of a brand-new TOTP before any reset.
        secret = base64.b32encode(os.urandom(20)).decode().rstrip("=")
        pending = _new_challenge(
            identity, device, RecoveryPasskeyChallenge.Kind.REENROLL, rp, origin,
            login_challenge_key=key, pending_encrypted_secret=_encrypt(secret),
            passkey=credential,
        )
        label = quote(f"Hookstride:{user.email}", safe="")
        uri = f"otpauth://totp/{label}?secret={secret}&issuer=Hookstride&algorithm=SHA1&digits=6&period=30"
        _audit(user, "mfa.backup_passkey_verified")
        return _reply({"proof_id": str(pending.pk), "uri": uri, "secret": secret})


class RecoveryReenrollCompleteView(RecoveryLoginView):
    @extend_schema(request=BackupPasskeyReenrollInput, responses={200: OpenApiTypes.OBJECT})
    @transaction.atomic
    def post(self, request):
        rp, origin = _rp()
        data = _validated(BackupPasskeyReenrollInput, request)
        user, device, key = _login(request, data)
        identity = RecoveryIdentity.objects.select_for_update().filter(user=user).first()
        if not identity:
            return _invalid()
        proof = _proof(
            data["proof_id"], identity, device, RecoveryPasskeyChallenge.Kind.REENROLL,
            rp, origin, login_challenge_key=key,
        )
        if not proof or not _active_keys(identity, rp, origin).filter(pk=proof.passkey_id).exists():
            return _invalid()
        proof.attempts += 1
        proof.save(update_fields=["attempts"])
        if proof.attempts > MAX_MFA_ATTEMPTS:
            _consume(proof)
            return _invalid()
        secret = _decrypt(proof.pending_encrypted_secret)
        counter = int(time.time()) // 30
        match = next((value for value in (counter - 1, counter, counter + 1)
                      if hmac.compare_digest(_totp(secret, value), data["code"])), None)
        if match is None:
            if proof.attempts >= MAX_MFA_ATTEMPTS:
                _consume(proof)
            return _invalid()
        now = timezone.now()
        codes = [secrets.token_hex(8) for _ in range(10)]
        # Atomic replacement: old MFA remains required before and new MFA
        # remains required after this commit, including old runtime replicas.
        device.encrypted_secret = proof.pending_encrypted_secret
        device.confirmed_at = now
        device.last_counter = match
        device.enrollment_deferred = False
        device.recovery_digests = [digest(f"mfa-recovery:{code}") for code in codes]
        device.save(update_fields=[
            "encrypted_secret", "confirmed_at", "last_counter", "enrollment_deferred",
            "recovery_digests",
        ])
        _revoke_browser_sessions(user, now)
        identity.recovery_epoch = uuid.uuid4()
        identity.recovered_at = now
        identity.save(update_fields=["recovery_epoch", "recovered_at"])
        ControlToken.objects.filter(user=user, is_active=True).update(
            is_active=False, revoked_at=now,
        )
        WorkspaceSAMLHandoff.objects.filter(
            binding__membership__user=user, consumed_at__isnull=True,
        ).update(consumed_at=now)
        RecoveryPasskeyChallenge.objects.filter(identity=identity).update(
            consumed_at=now, pending_encrypted_secret="",
        )
        transaction.on_commit(lambda: cache.delete_many([
            key, key + ":attempts", key + ":enrollments", key + ":login_method",
            key + ":recovery_epoch", key + ":identity_stamp",
        ]))
        _audit(user, "mfa.backup_passkey_recovered")
        # No login/control credential issues from a recovery endpoint. User
        # must sign in again and verify the replacement authenticator.
        return _reply({"recovery_codes": codes, "sign_in_again": True})
