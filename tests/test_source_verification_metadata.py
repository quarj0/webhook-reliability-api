"""Configured source method is safe metadata, independent of receipt health."""
from types import SimpleNamespace

import pytest

from apps.ingress.control_api import _source_verification


@pytest.mark.parametrize(("provider", "uses_go", "method"), [
    ("custom", False, "timestamp_hmac_sha256"),
    ("custom", True, "timestamp_hmac_sha256"),
    ("github", False, "hmac_sha256"),
    ("stripe", False, "timestamp_hmac_sha256"),
    ("paystack", False, "paystack_hmac_sha512"),
    ("shopify", True, "hmac_sha256"),
    ("checkout", True, "hmac_sha256"),
    ("sumsub", True, "sumsub_digest"),
    ("standard_webhooks", True, "standard_webhooks"),
    ("gitbucket", True, "hmac_sha256"),
    ("medusa_cloud", True, None),
    ("unknown", True, None),
    ("checkout", False, None),
    ("github", True, "hmac_sha256"),
    ("stripe", True, "timestamp_hmac_sha256"),
    ("paystack", True, "paystack_hmac_sha512"),
    ("braintree", True, None),
])
def test_configured_source_verification_metadata(provider, uses_go, method):
    # No signing secret or decrypted credential is passed to this serializer.
    source = SimpleNamespace(provider=provider, uses_go=uses_go)
    assert _source_verification(source) == {
        "verification_scheme": method,
        "deduplication_enabled": True if method else None,
    }
