"""Production-safe credential redaction regressions for Go history keys."""
import json

from apps.webhooks.log_redaction import REDACTED, safe_body, safe_headers, safe_text, sensitive_key


def test_history_credential_is_redacted_in_diagnostics():
    credential = "whdr_" + "a1" * 32
    assert safe_text("history key: " + credential) == "history key: " + REDACTED
    assert safe_text("history key: " + credential.upper()) == "history key: " + REDACTED
    assert json.loads(safe_body({"message": credential})) == {"message": REDACTED}
    assert safe_headers({"X-Request-ID": credential}) == {"X-Request-ID": REDACTED}


def test_history_credential_redaction_preserves_normal_text():
    assert safe_text("history read completed") == "history read completed"
    assert safe_text("whdr_short") == "whdr_short"


def test_sensitive_key_normalization_handles_long_acronyms():
    assert sensitive_key("APIKey")
    assert sensitive_key("accessToken")
    assert sensitive_key("ACCESS-TOKEN")
    assert sensitive_key("customPrivateKey")
    assert sensitive_key("a" * 100_000 + "APIKey")
    assert sensitive_key("A" * 100_000 + "Token")
    assert not sensitive_key("A" * 100_000)
    assert not sensitive_key("HTTPStatusCode")
