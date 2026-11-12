"""Destination signing-key encryption and versioned deployment-key rotation."""

import base64
import binascii
import json
import os
import re

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

PREFIX = "hs-signing:v1:"


def keyring():
    try:
        raw = settings.WEBHOOK_SIGNING_KEYS
        values = json.loads(raw) if isinstance(raw, str) else raw
        if not isinstance(values, dict) or not values:
            raise ValueError
        keys = {}
        for name, encoded in values.items():
            if not re.fullmatch(r"[a-zA-Z0-9_-]{1,32}", name) or not isinstance(encoded, str):
                raise ValueError
            value = base64.b64decode(encoded.encode("ascii"), altchars=b"-_", validate=True)
            if len(value) != 32:
                raise ValueError
            keys[name] = value
        if settings.WEBHOOK_SIGNING_ACTIVE_KEY_ID not in keys:
            raise ValueError
        return keys
    except (ValueError, TypeError, UnicodeError, binascii.Error) as exc:
        raise ImproperlyConfigured(
            "Configure WEBHOOK_SIGNING_KEYS with 32-byte base64 keys and a valid active key ID."
        ) from exc


def _aad(endpoint_id, project_id):
    return f"hookstride:outbound:v1:{project_id}:{endpoint_id}".encode("ascii")


def encrypt_signing_secret(secret, endpoint_id, project_id):
    if not isinstance(secret, str) or not secret:
        raise ValueError("A destination signing secret is required.")
    name = settings.WEBHOOK_SIGNING_ACTIVE_KEY_ID
    nonce = os.urandom(12)
    encrypted = AESGCM(keyring()[name]).encrypt(
        nonce, secret.encode("utf-8"), _aad(endpoint_id, project_id)
    )
    return PREFIX + name + ":" + base64.urlsafe_b64encode(nonce + encrypted).decode("ascii")


def encrypted_key_id(ciphertext):
    if not isinstance(ciphertext, str) or not ciphertext.startswith(PREFIX):
        raise ValueError("Unsupported destination signing-key format.")
    name, separator, encoded = ciphertext[len(PREFIX) :].partition(":")
    if not separator or not name or not encoded:
        raise ValueError("Invalid encrypted destination signing key.")
    return name


def decrypt_signing_secret(ciphertext, endpoint_id, project_id):
    try:
        name = encrypted_key_id(ciphertext)
        keys = keyring()
        if name not in keys:
            raise ValueError
        encoded = ciphertext[len(PREFIX) + len(name) + 1 :]
        raw = base64.b64decode(encoded.encode("ascii"), altchars=b"-_", validate=True)
        if len(raw) < 29:
            raise ValueError
        return (
            AESGCM(keys[name])
            .decrypt(raw[:12], raw[12:], _aad(endpoint_id, project_id))
            .decode("utf-8")
        )
    except (InvalidTag, ValueError, TypeError, UnicodeError, binascii.Error) as exc:
        raise ValueError("Destination signing key could not be decrypted.") from exc
