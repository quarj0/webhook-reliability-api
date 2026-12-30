"""Production-safe credential redaction regressions for Go history keys."""
import json
from time import monotonic

from apps.webhooks.log_redaction import (
    REDACTED,
    safe_body,
    safe_headers,
    safe_text,
    safe_url,
    safe_value,
)


def test_history_credential_is_redacted_in_diagnostics():
    credential = "whdr_" + "a1" * 32
    assert safe_text("history key: " + credential) == "history key: " + REDACTED
    assert safe_text("history key: " + credential.upper()) == "history key: " + REDACTED
    assert json.loads(safe_body({"message": credential})) == {"message": REDACTED}
    assert safe_headers({"X-Request-ID": credential}) == {"X-Request-ID": REDACTED}


def test_history_credential_redaction_preserves_normal_text():
    assert safe_text("history read completed") == "history read completed"
    assert safe_text("whdr_short") == "whdr_short"


def test_scoped_and_new_credential_families_cannot_leak_in_keys_or_text():
    for credential in (
        "whrks_" + "a1" * 8 + "_fixture-tail-",
        "whpor_" + "a" * 42 + "-",
        "whsec_" + "a" * 42 + "=",
        "whprobe_" + "a1" * 32,
        "whmtls_" + "a1" * 32,
        "whrsam_" + "a1" * 8 + "_fixture-tail-",
    ):
        assert safe_text(credential) == REDACTED
        assert list(safe_value({credential: "fixture"})) == [REDACTED]
        assert safe_headers({"X-Request-ID": credential}) == {"X-Request-ID": REDACTED}
        assert credential not in safe_body({"message": credential})


def test_opaque_headers_and_internal_addresses_never_enter_diagnostics():
    result = safe_headers({
        "Content-Type": "application/json; boundary=opaque-fixture-secret",
        "User-Agent": "opaque-fixture-secret",
        "X-Request-ID": "opaque-fixture-secret",
        "Webhook-Signature": "opaque-fixture-secret",
        "X-Webhook-Timestamp": "123456",
        "X-Webhook-ID": "opaque-fixture-secret",
        "X-Unknown-Secret": "opaque-fixture-secret",
    })
    assert result == {
        "Content-Type": "application/json",
        "User-Agent": REDACTED,
        "X-Request-ID": REDACTED,
        "Webhook-Signature": REDACTED,
        "X-Webhook-Timestamp": "123456",
        "X-Webhook-ID": REDACTED,
    }
    assert safe_headers({"Retry-After": "120", "Content-Length": "42"}, response=True) == {
        "Retry-After": "120", "Content-Length": "42",
    }
    assert safe_headers({"Retry-After": "opaque-secret"}, response=True) == {
        "Retry-After": REDACTED,
    }
    for address in ("10.0.0.5", "169.254.169.254", "fd00::1", "database.internal"):
        url = f"https://[{address}]/hook" if ":" in address else f"https://{address}/hook"
        assert address not in safe_url(url)
        assert address not in safe_text(f"connection to {address} denied")
    assert "10.0.0.5" not in safe_text("connection to 10.0.0.5:5432 denied")
    assert safe_url("https://example.com/hook") == "https://example.com/hook"


def test_internal_hostname_redaction_is_linear_on_valid_large_payload():
    # 32 KiB public dotted text previously retried overlapping prefixes
    # at every label boundary under the delivery row lock.
    public = "a." * 16000 + "com"
    start = monotonic()
    assert safe_text(public, limit=len(public) + 1) == public
    assert "TRUNCATED" in safe_body({"message": public}, limit=8192)
    near_max = "a." * 130000 + "com"
    assert "TRUNCATED" in safe_text(near_max, limit=8192)
    assert "TRUNCATED" in safe_body({"message": near_max}, limit=8192)
    assert monotonic() - start < 3, "Hostname redaction scaled superlinearly"
    oversized = "private.internal." + "x" * (256 * 1024)
    assert safe_text(oversized) == "[TRUNCATED]"
    assert safe_body(oversized) == "[TRUNCATED]"
    assert safe_value({oversized: "fixture"}) == {"[TRUNCATED]": REDACTED}
    # A blocked suffix anywhere in this maximal token remains conservative.
    assert safe_text("a." * 16000 + "internal", limit=128) == REDACTED
    for name in ("database.internal", "sub.home.arpa", "localhost",
                 "private.test", "metadata.invalid", "foo.internal-escape",
                 "a.local.example.com"):
        assert name not in safe_text("connection to " + name + " refused")
    assert safe_text("A regular test and example.com are public.") == (
        "A regular test and example.com are public."
    )
