"""TOTP-based step-up authentication with encrypted secrets and recovery codes."""

import base64
import hashlib
import hmac
import os
import secrets
import struct
import time
from urllib.parse import quote

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.controlplane.models import UserMFA
from apps.security.passwordless import digest, email_address


def _encryption_key():
    return hashlib.sha256(
        b"webhook-controlplane-mfa-v1:" + settings.SECRET_KEY.encode()
    ).digest()


def _encrypt(secret):
    nonce = os.urandom(12)
    data = nonce + AESGCM(_encryption_key()).encrypt(
        nonce, secret.encode(), b"webhook-mfa-v1"
    )
    return base64.urlsafe_b64encode(data).decode()


def _decrypt(value):
    raw = base64.urlsafe_b64decode(value.encode())
    return (
        AESGCM(_encryption_key())
        .decrypt(raw[:12], raw[12:], b"webhook-mfa-v1")
        .decode()
    )


def _totp(secret, counter):
    key = base64.b32decode(secret, casefold=True)
    mac = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = mac[-1] & 15
    number = struct.unpack(">I", mac[offset : offset + 4])[0] & 0x7FFFFFFF
    return f"{number % 1000000:06d}"


@transaction.atomic
def start_enrollment(user):
    user = get_user_model().objects.select_for_update().get(pk=user.pk)
    if UserMFA.objects.filter(user=user, confirmed_at__isnull=False).exists():
        raise ValidationError("MFA is already enabled.")
    secret = base64.b32encode(os.urandom(20)).decode().rstrip("=")
    device, _ = UserMFA.objects.update_or_create(
        user=user,
        defaults={
            "encrypted_secret": _encrypt(secret),
            "confirmed_at": None,
            "last_counter": -1,
            "recovery_digests": [],
        },
    )
    label = quote(f"Hookstride:{user.email}", safe="")
    issuer = quote("Hookstride", safe="")
    uri = (
        f"otpauth://totp/{label}?secret={secret}&issuer={issuer}"
        "&algorithm=SHA1&digits=6&period=30"
    )
    return uri, secret


@transaction.atomic
def check_code(user, code, *, enrolling=False):
    try:
        device = UserMFA.objects.select_for_update().get(user=user)
    except UserMFA.DoesNotExist:
        raise ValidationError("MFA is not configured.") from None
    if enrolling and device.confirmed_at:
        raise ValidationError("MFA is already enabled.")
    if not device.encrypted_secret or (not enrolling and not device.confirmed_at):
        raise ValidationError("MFA enrollment is incomplete.")
    token = str(code).strip().replace(" ", "")
    if not token.isdigit() or len(token) != 6:
        if not enrolling and len(token) > 12:
            return _consume_recovery(device, token)
        raise ValidationError("Invalid authentication code.")
    counter = int(time.time()) // 30
    secret = _decrypt(device.encrypted_secret)
    for current in (counter - 1, counter, counter + 1):
        if current > device.last_counter and hmac.compare_digest(
            _totp(secret, current), token
        ):
            device.last_counter = current
            if enrolling:
                device.confirmed_at = timezone.now()
                device.enrollment_deferred = False
                recovery = [secrets.token_hex(8) for _ in range(10)]
                device.recovery_digests = [
                    digest(f"mfa-recovery:{c}") for c in recovery
                ]
                device.save(
                    update_fields=[
                        "confirmed_at", "enrollment_deferred", "last_counter", "recovery_digests"
                    ]
                )
                return recovery
            device.save(update_fields=["last_counter"])
            return True
    raise ValidationError("Invalid authentication code.")


def _consume_recovery(device, token):
    token_hash = digest(f"mfa-recovery:{token}")
    if token_hash not in device.recovery_digests:
        raise ValidationError("Invalid authentication code.")
    device.recovery_digests.remove(token_hash)
    device.save(update_fields=["recovery_digests"])
    return True


@transaction.atomic
def rotate_recovery_codes(user, current_code):
    """Replace every existing recovery code after verifying a fresh MFA factor.

    A successful rotation revokes all previous codes immediately; no old
    code can be used after this transaction commits.
    """
    check_code(user, current_code)
    device = UserMFA.objects.select_for_update().get(
        user=user, confirmed_at__isnull=False
    )
    codes = [secrets.token_hex(8) for _ in range(10)]
    device.recovery_digests = [digest(f"mfa-recovery:{code}") for code in codes]
    device.save(update_fields=["recovery_digests"])
    return codes


def has_mfa(user):
    return UserMFA.objects.filter(user=user, confirmed_at__isnull=False).exists()


def mark_session_mfa_verified(request, user):
    """Bind successful MFA to this browser session and enrollment generation."""
    confirmed_at = (
        UserMFA.objects.filter(user=user, confirmed_at__isnull=False)
        .values_list("confirmed_at", flat=True)
        .first()
    )
    if confirmed_at is None:
        raise ValidationError("MFA must be enrolled before confirming the session.")
    request.session["auth_mfa_verified_user_id"] = str(user.pk)
    request.session["auth_mfa_verified_enrollment"] = confirmed_at.isoformat()


def session_mfa_verified(request):
    """Enrollment alone is insufficient; every privileged session needs MFA."""
    user = request.user
    if not user.is_authenticated:
        return False
    if request.session.get("auth_mfa_verified_user_id") != str(user.pk):
        return False
    confirmed_at = (
        UserMFA.objects.filter(user=user, confirmed_at__isnull=False)
        .values_list("confirmed_at", flat=True)
        .first()
    )
    return confirmed_at is not None and (
        request.session.get("auth_mfa_verified_enrollment") == confirmed_at.isoformat()
    )


def sign_in_identity_stamp(user):
    """Invalidate pending proof when the primary identity/password generation changes."""
    return digest(
        f"mfa-identity:v1:{user.pk}:{email_address(user.email)}:{user.get_session_auth_hash()}"
    )


def start_session_mfa_challenge(request, user):
    """Require a verified second factor for an already authenticated session."""
    request.session["auth_mfa_pending_id"] = user.pk
    request.session["auth_mfa_pending_at"] = time.time()
    request.session["auth_mfa_pending_identity"] = sign_in_identity_stamp(user)
