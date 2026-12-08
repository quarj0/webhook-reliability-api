"""Checkout write fence for the USD billing rollout."""

from hashlib import sha256

from django.conf import settings


def checkout_mode():
    return settings.HOOKSTRIDE_CHECKOUT_MODE


def checkout_lane():
    if checkout_mode() != "usd":
        return None
    origin = settings.HOOKSTRIDE_FRONTEND_ORIGIN
    key = settings.PAYSTACK_SECRET_KEY
    if origin == "https://hookstride.com" and key.startswith("sk_live_"):
        return "live"
    if origin == "https://hookstride-dev.quarjoba.workers.dev" and key.startswith("sk_test_"):
        return "test"
    return None


def paystack_key_fingerprint():
    return sha256(settings.PAYSTACK_SECRET_KEY.encode()).hexdigest()
