"""Standard Webhooks symmetric signing over exact unmodified delivery bytes."""

import base64
import binascii
import hmac


def decode_secret(secret: str) -> bytes:
    try:
        if not secret.startswith("whsec_"):
            raise ValueError
        encoded = secret[6:]
        key = base64.b64decode(encoded, validate=True)
        if not 24 <= len(key) <= 64 or base64.b64encode(key).decode("ascii") != encoded:
            raise ValueError
        return key
    except (ValueError, binascii.Error):
        raise ValueError("Invalid Standard Webhooks signing secret.") from None


def signing_headers(secret: str, message_id: str, timestamp: str, body: bytes) -> dict[str, str]:
    key = decode_secret(secret)
    signature = base64.b64encode(
        hmac.digest(key, f"{message_id}.{timestamp}.".encode("ascii") + body, "sha256")
    ).decode("ascii")
    return {
        "Webhook-Id": message_id,
        "Webhook-Timestamp": timestamp,
        "Webhook-Signature": "v1," + signature,
    }
