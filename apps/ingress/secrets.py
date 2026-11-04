"""Authenticated encryption of webhook provider credentials, independent of Django cookies."""

import base64
import binascii
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

PREFIX = "enc:v1:"


def _key():
    encoded = settings.WEBHOOK_INGRESS_ENCRYPTION_KEY
    try:
        value = base64.urlsafe_b64decode(encoded.encode("ascii"))
    except (ValueError, UnicodeEncodeError, binascii.Error) as exc:
        raise ImproperlyConfigured("Invalid WEBHOOK_INGRESS_ENCRYPTION_KEY.") from exc
    if len(value) != 32:
        raise ImproperlyConfigured(
            "WEBHOOK_INGRESS_ENCRYPTION_KEY must be a URL-safe base64 32-byte key."
        )
    return value


def encrypt_secret(secret: str, source_id) -> str:
    if not secret:
        raise ValueError("A webhook signing secret is required.")
    nonce = os.urandom(12)
    data = AESGCM(_key()).encrypt(
        nonce, secret.encode("utf-8"), str(source_id).encode()
    )
    return PREFIX + base64.urlsafe_b64encode(nonce + data).decode("ascii")


def decrypt_secret(ciphertext: str, source_id) -> str:
    if not ciphertext.startswith(PREFIX):
        raise ValueError("Refusing to read a plaintext or unsupported signing secret.")
    try:
        raw = base64.urlsafe_b64decode(ciphertext[len(PREFIX) :].encode("ascii"))
        if len(raw) < 29:
            raise ValueError("Invalid encrypted secret.")
        return (
            AESGCM(_key()).decrypt(raw[:12], raw[12:], str(source_id).encode()).decode()
        )
    except (InvalidTag, ValueError, UnicodeError, binascii.Error) as exc:
        raise ValueError("Could not decrypt stored webhook credential.") from exc
