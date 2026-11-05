"""Verification of Paystack's timestamped and legacy webhook signatures."""

import hashlib
import hmac
import re
import time


def verify_paystack_signature(
    raw_body: bytes, headers, *, webhook_secret: str = "", legacy_secret: str = ""
) -> bool:
    """Prefer the timestamped signing secret; legacy fallback is for old endpoints only."""
    signature_header = headers.get("paystack-signature", "")
    if signature_header and webhook_secret:
        parts = [part.strip().split("=", 1) for part in signature_header.split(",") if "=" in part]
        timestamps = [value for key, value in parts if key == "t"]
        if len(timestamps) != 1 or not re.fullmatch(r"[0-9]{1,12}", timestamps[0]):
            return False
        stamp = timestamps[0]
        if abs(time.time() - int(stamp)) > 300:
            return False
        expected = hmac.new(
            webhook_secret.encode("utf-8"), stamp.encode("ascii") + b"." + raw_body, hashlib.sha512
        ).hexdigest()
        for key, value in parts:
            if key != "v1":
                continue
            key_id, separator, supplied = value.partition(":")
            if separator and re.fullmatch(r"whk_[A-Za-z0-9_-]+", key_id) and re.fullmatch(
                r"[0-9a-f]{128}", supplied
            ) and hmac.compare_digest(expected, supplied):
                return True
        return False

    # Never use an API key to verify an endpoint configured with a whsec_ secret.
    if webhook_secret or not legacy_secret:
        return False
    legacy = headers.get("x-paystack-signature", "")
    if not re.fullmatch(r"[0-9a-fA-F]{128}", legacy):
        return False
    expected = hmac.new(legacy_secret.encode("utf-8"), raw_body, hashlib.sha512).hexdigest()
    return hmac.compare_digest(expected, legacy.lower())
