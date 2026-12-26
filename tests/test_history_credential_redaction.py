"""Production-safe credential redaction regressions for Go history keys."""
import json

from apps.webhooks.log_redaction import REDACTED, safe_body, safe_headers, safe_text


def test_history_credential_is_redacted_in_diagnostics():
    credential = "whdr_" + "a1" * 32
    assert safe_text("history key: " + credential) == "history key: " + REDACTED
    assert safe_text("history key: " + credential.upper()) == "history key: " + REDACTED
    assert json.loads(safe_body({"message": credential})) == {"message": REDACTED}
    assert safe_headers({"X-Request-ID": credential}) == {"X-Request-ID": REDACTED}


def test_history_credential_redaction_preserves_normal_text():
    assert safe_text("history read completed") == "history read completed"
    assert safe_text("whdr_short") == "whdr_short"


def test_polling_credential_is_redacted_without_altering_normal_text():
    credential = "whpc_" + "c2" * 32
    assert safe_text("consumer " + credential) == "consumer " + REDACTED
    assert safe_headers({"X-Request-ID": credential}) == {"X-Request-ID": REDACTED}
    assert json.loads(safe_body({"description": credential})) == {"description": REDACTED}
    assert safe_text("whpc_short sample") == "whpc_short sample"


def test_all_hookstride_bearer_families_are_redacted_at_read_and_support_boundaries():
    from apps.support.api import stored_text_has_credentials
    from apps.support.policy import is_safe_answer

    # Synthetic strings use each issuer's actual shape, including legal
    # non-word final characters of URL-safe and standard base64 keys.
    urlsafe = "Ab_0" * 10 + "xy-"
    prefixed = [f"{prefix}_{'a1' * 8}_{urlsafe}" for prefix in (
        "whrk", "whrks", "whrctl", "whrsam", "whrr",
    )]
    service = [f"{prefix}_{'b2' * 32}" for prefix in (
        "whdr", "whpc", "whmtls", "whrr", "whprobe", "whtest",
    )]
    for credential in prefixed + service + ["whpor_" + urlsafe, "whsec_" + "dGVzdA=="]:
        assert safe_text(f"Fixture {credential}.") == f"Fixture {REDACTED}."
        assert safe_headers({"X-Request-ID": credential}) == {"X-Request-ID": REDACTED}
        assert json.loads(safe_body({"description": credential})) == {
            "description": REDACTED,
        }
        assert json.loads(safe_body({credential: "fixture"})) == {REDACTED: "fixture"}
        assert stored_text_has_credentials(credential)
        assert not is_safe_answer(f"Here is the value {credential}.")


def test_safe_redaction_preserves_nonsecret_references_and_prefix_guidance():
    from apps.support.api import stored_text_has_credentials
    from apps.support.policy import is_safe_answer

    for value in ("Create a whpor_ portal credential.", "whtest_short", "whr_" + "a1" * 16):
        assert safe_text(value) == value
        assert not stored_text_has_credentials(value)
        assert is_safe_answer(value)
