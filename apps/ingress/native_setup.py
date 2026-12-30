"""Exact managed provider setup roster, independent of the public verifier catalog."""
import base64
import binascii

NATIVE_SETUP_PROVIDERS = {
    "checkout": "Checkout.com",
    "sumsub": "Sumsub",
    "standard_webhooks": "Standard Webhooks",
}
NATIVE_SETUP_HEADER = "X-Hookstride-Native-Setup"


def valid_native_secret(provider, secret):
    if not isinstance(secret, str):
        return False
    if provider != "standard_webhooks":
        return len(secret.strip()) >= 16
    if not secret.startswith("whsec_") or len(secret) > 255:
        return False
    encoded = secret.removeprefix("whsec_")
    try:
        raw = base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error):
        return False
    return 16 <= len(raw) <= 64 and base64.b64encode(raw).decode("ascii") == encoded
